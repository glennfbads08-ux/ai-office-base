#!/usr/bin/env python3
"""Upload a full-size video to a Meta ad account's media library (no browser, no size limit of the browser tool).

Only checks access and uploads. It can't create, change, publish or turn on ads.
Key: META_ADS_TOKEN (System User token with ads_management + ads_read), loaded from the office's key file. Never printed.

  python3 tools/upload-ad-video.py check --account <ad-account-id>
  python3 tools/upload-ad-video.py upload --approval A-020 --account <ad-account-id> --video final.mp4 --name "My video"
      Refuses unless that approval is marked Approved in approvals.md and names that ad account.
  Covers: Meta refuses custom thumbnails on ad-account videos by API (error 100); set the cover by hand in Ads Manager.
  python3 tools/upload-ad-video.py status --video-id 123

Standard library only.
"""
import argparse
import importlib.util
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("post_meta", os.path.join(HERE, "post-meta.py"))
pm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pm)

GRAPH = pm.GRAPH
GRAPH_VIDEO = GRAPH.replace("graph.facebook.com", "graph-video.facebook.com")


def token():
    t = pm.load_env().get("META_ADS_TOKEN")
    if not t:
        pm.die("META_ADS_TOKEN is missing or empty in the key file.")
    return t


def api(method, url, tok, data=None, ctype=None, timeout=300):
    headers = {"Authorization": "Bearer " + tok}
    if ctype:
        headers["Content-Type"] = ctype
    return pm.call(method, url, data=data, headers=headers, timeout=timeout)


def multipart(fields, chunk):
    b = uuid.uuid4().hex
    out = b""
    for k, v in fields.items():
        out += f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
    out += (f'--{b}\r\nContent-Disposition: form-data; name="video_file_chunk"; filename="chunk.mp4"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n").encode()
    return out + chunk + f"\r\n--{b}--\r\n".encode(), f"multipart/form-data; boundary={b}"


def check(tok, account):
    perms = api("GET", f"{GRAPH}/me/permissions", tok).get("data", [])
    granted = {p["permission"] for p in perms if p.get("status") == "granted"}
    for need in ("ads_management", "ads_read"):
        print(f"{need}: {'yes' if need in granted else 'MISSING'}")
    acc = api("GET", f"{GRAPH}/act_{account}?fields=name,currency,account_status", tok)
    print(f"Ad account: {acc.get('id')} name={acc.get('name')} currency={acc.get('currency')} status={acc.get('account_status')}")


def approved(aid, account):
    with open(pm.APPROVALS) as f:
        for line in f:
            if re.match(rf"\|\s*{re.escape(aid)}\s*\|", line):
                cells = [c.strip() for c in line.split("|")]
                return len(cells) > 4 and cells[4].startswith("Approved") and account in line
    return False


def upload(tok, account, path, name):
    size = os.path.getsize(path)
    url = f"{GRAPH_VIDEO}/act_{account}/advideos"
    s = api("POST", url, tok, data={"upload_phase": "start", "file_size": size})
    session, vid = s["upload_session_id"], s["video_id"]
    start, end = int(s["start_offset"]), int(s["end_offset"])
    print(f"Started: video id {vid}, {size / 1e6:.0f} MB", flush=True)
    with open(path, "rb") as f:
        while start < end:
            f.seek(start)
            body, ctype = multipart(
                {"upload_phase": "transfer", "upload_session_id": session, "start_offset": start}, f.read(end - start))
            r = api("POST", url, tok, data=body, ctype=ctype)
            start, end = int(r["start_offset"]), int(r["end_offset"])
            print(f"  {start / size:.0%}", flush=True)
    r = api("POST", url, tok, data={"upload_phase": "finish", "upload_session_id": session, "title": name, "name": name})
    print(f"Finished: success={r.get('success')} video id {vid}", flush=True)
    return vid


def status(tok, vid):
    r = api("GET", f"{GRAPH}/{vid}?fields=id,title,length,status", tok)
    print(json.dumps(r))
    return (r.get("status") or {}).get("video_status")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--account", required=True)
    u = sub.add_parser("upload")
    for a in ("--approval", "--account", "--video", "--name"):
        u.add_argument(a, required=True)
    st = sub.add_parser("status")
    st.add_argument("--video-id", required=True)
    a = ap.parse_args()
    if a.cmd == "upload":
        if not approved(a.approval, a.account):
            pm.die(f"{a.approval} isn't marked Approved for ad account {a.account} in approvals.md.")
        if not os.path.isfile(a.video):
            pm.die(f"No such file: {a.video}")
    tok = token()
    if a.cmd == "check":
        check(tok, a.account)
    elif a.cmd == "status":
        status(tok, a.video_id)
    else:
        vid = upload(tok, a.account, a.video, a.name)
        for _ in range(30):
            if status(tok, vid) in ("ready", "error"):
                break
            time.sleep(10)


if __name__ == "__main__":
    main()
