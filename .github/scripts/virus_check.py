#!/usr/bin/env python3
"""Virus check for one JR Store release: every file (except .sha256) is checked by VirusTotal
(about 70 antivirus engines). The real result is written into the release notes as one line per file:
    - VirusTotal (JR-Net-Meter.apk): 0/66 https://www.virustotal.com/gui/file/<sha256>
The website shows it next to the Download button. Nothing is invented: no key or no result = no line.
Only the Python standard library. Free VirusTotal API: max 4 requests per minute, so we wait between calls."""
import hashlib, json, os, re, sys, time, urllib.error, urllib.request, uuid

VT = "https://www.virustotal.com/api/v3"
KEY = os.environ.get("VT_API_KEY", "").strip()
GH = os.environ["GITHUB_API_URL"] + "/repos/" + os.environ["GITHUB_REPOSITORY"]
GH_TOKEN = os.environ["GITHUB_TOKEN"]
TAG = os.environ["TAG"].strip()
GAP = 16  # seconds between VirusTotal calls (4 per minute)


def http(url, data=None, headers=None, method=None, timeout=300):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read()


def gh(path, body=None, method=None):
    h = {"Authorization": "Bearer " + GH_TOKEN, "Accept": "application/vnd.github+json"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    return json.loads(http(GH + path, data, h, method)[1] or b"{}")


def vt(path, data=None, headers=None, method=None, url=None):
    time.sleep(GAP)
    h = {"x-apikey": KEY, "accept": "application/json"}
    h.update(headers or {})
    try:
        return json.loads(http(url or VT + path, data, h, method)[1])
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def count(stats):
    bad = int(stats.get("malicious", 0)) + int(stats.get("suspicious", 0))
    total = bad + int(stats.get("undetected", 0)) + int(stats.get("harmless", 0))
    return bad, total


def scan(name, blob):
    sha = hashlib.sha256(blob).hexdigest()
    known = vt("/files/" + sha)
    stats = (known or {}).get("data", {}).get("attributes", {}).get("last_analysis_stats")
    if stats and count(stats)[1] > 0:
        print(f"{name}: already known to VirusTotal")
        return sha, count(stats)
    # Upload (files over 32 MB need a one-time upload address).
    target = None
    if len(blob) > 32 * 1024 * 1024:
        target = vt("/files/upload_url")["data"]
    b = uuid.uuid4().hex
    body = (f"--{b}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\n"
            "Content-Type: application/octet-stream\r\n\r\n").encode() + blob + f"\r\n--{b}--\r\n".encode()
    up = vt("/files", body, {"Content-Type": "multipart/form-data; boundary=" + b}, "POST", url=target)
    aid = up["data"]["id"]
    print(f"{name}: uploaded, waiting for the result")
    for _ in range(60):  # up to about 16 minutes
        a = vt("/analyses/" + aid)
        attr = (a or {}).get("data", {}).get("attributes", {})
        if attr.get("status") == "completed":
            return sha, count(attr.get("stats", {}))
    raise SystemExit(f"{name}: VirusTotal did not finish in time; run this workflow again later.")


def main():
    if not KEY:
        print("VT_API_KEY secret is not set. Nothing to do (no result is shown on the website).")
        return 0
    rel = gh("/releases/tags/" + TAG)
    lines = []
    for asset in rel.get("assets", []):
        name = asset["name"]
        if name.endswith(".sha256"):
            continue
        blob = http(asset["browser_download_url"])[1]  # public file; no token sent to the download host
        sha, (bad, total) = scan(name, blob)
        if total == 0:
            print(f"{name}: no engine result yet; skipped")
            continue
        print(f"{name}: {bad}/{total}")
        lines.append(f"- VirusTotal ({name}): {bad}/{total} https://www.virustotal.com/gui/file/{sha}")
    if not lines:
        return 0
    body = rel.get("body") or ""
    kept = [l for l in body.rstrip("\n").split("\n") if not re.match(r"^- VirusTotal \(", l)]
    new = "\n".join(kept).rstrip("\n") + "\n" + "\n".join(lines) + "\n"
    if new != body:
        gh(f"/releases/{rel['id']}", {"body": new}, "PATCH")
        print("Release notes updated.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
