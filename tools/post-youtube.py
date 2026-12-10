#!/usr/bin/env python3
"""Upload a finished video to the user's YouTube channel through the official YouTube Data API (no browser clicking).

Keys (in the office's .env, never in code): YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET (from a Google Cloud
"Desktop app" OAuth client) and YOUTUBE_REFRESH_TOKEN (written by `auth`). Never prints a key.

  python3 tools/post-youtube.py auth
      One time: opens Google sign-in in the browser; the user picks his channel and allows it.
      Saves YOUTUBE_REFRESH_TOKEN into .env by itself.

  python3 tools/post-youtube.py check
      Shows which channel the keys reach. Posts nothing.

  python3 tools/post-youtube.py set-cover --video-id ABC123 --cover cover.png
      Sets the thumbnail on a video already on the channel (fix for a missing cover).

  python3 tools/post-youtube.py publish-now --approval A-014 --video-id ABC123
      Makes a private or scheduled video public right now (needs the approval marked Approved).

  python3 tools/post-youtube.py post --approval A-005 --video final.mp4 --title "..." \
      --description-file yt.txt --cover cover.png [--tags "a,b,c"] [--privacy public|unlisted|private] \
      [--publish-at 2026-12-01T08:00:00+08:00] [--category 22]
      Uploads. Refuses unless that approval ID is marked Approved in brain/10-Office/approvals.md.
      --publish-at schedules it (uploads as private, goes public at that time).

Note: Google's current docs (checked 2026-11-30) say uploads from unaudited projects are NOT locked to Private,
and the default quota allows 100 uploads a day, so no audit is needed. If YouTube ever forces Private, the script says so.

Standard library only (uses macOS `sips` to shrink a cover over 2 MB).
"""
import argparse
import base64
import hashlib
import http.server
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV = os.path.join(ROOT, ".env")
APPROVALS = os.path.join(ROOT, "brain", "10-Office", "approvals.md")
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/youtube/v3"
UPLOAD = "https://www.googleapis.com/upload/youtube/v3"
SCOPES = "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly https://www.googleapis.com/auth/youtube"  # youtube = change videos already up (e.g. make public now); added 2026-12-06


def die(msg):
    print(f"STOPPED: {msg}")
    sys.exit(1)


def load_env():
    env = {}
    try:
        with open(ENV) as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    env[k.strip()] = v.strip().strip('"').strip("'")
    except FileNotFoundError:
        pass
    return env


def save_env(key, value):
    """Set key=value in .env (replace the line if there, else add it). Keeps the file private (600)."""
    lines = []
    if os.path.exists(ENV):
        with open(ENV) as f:
            lines = f.read().splitlines()
    out, done = [], False
    for line in lines:
        if line.split("=", 1)[0].strip() == key:
            out.append(f"{key}={value}")
            done = True
        else:
            out.append(line)
    if not done:
        out.append(f"{key}={value}")
    with open(ENV, "w") as f:
        f.write("\n".join(out) + "\n")
    os.chmod(ENV, 0o600)


def call(method, url, params=None, data=None, headers=None, timeout=120, want_headers=False):
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    if isinstance(data, dict):
        data = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = json.loads(r.read() or b"{}")
            return (body, r.headers) if want_headers else body
    except urllib.error.HTTPError as e:
        try:
            raw = json.loads(e.read())
            err = raw.get("error", {})
            msg = err.get("message") if isinstance(err, dict) else f"{err}: {raw.get('error_description', '')}"
        except Exception:
            msg = str(e)
        die(f"Google said: {msg} (HTTP {e.code} on {url.split('?')[0]})")


def client(env):
    cid = env.get("YOUTUBE_CLIENT_ID") or die("YOUTUBE_CLIENT_ID is missing from .env.")
    sec = env.get("YOUTUBE_CLIENT_SECRET") or die("YOUTUBE_CLIENT_SECRET is missing from .env.")
    return cid, sec


def access_token(env):
    cid, sec = client(env)
    rt = env.get("YOUTUBE_REFRESH_TOKEN") or die("not signed in yet. Run: python3 tools/post-youtube.py auth")
    return call("POST", TOKEN_URL, data={"client_id": cid, "client_secret": sec,
                                         "refresh_token": rt, "grant_type": "refresh_token"})["access_token"]


def auth(env):
    cid, sec = client(env)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    got = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if "code" in q or "error" in q:
                got.update({k: v[0] for k, v in q.items()})
                msg = "Done. You can close this tab and go back to Claude." if "code" in q else "Not allowed. You can close this tab."
            else:
                msg = "Waiting..."
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(msg.encode())

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    redirect = f"http://127.0.0.1:{srv.server_port}"
    url = AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": cid, "redirect_uri": redirect, "response_type": "code", "scope": SCOPES,
        "access_type": "offline", "prompt": "consent", "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256"})
    print("Opening Google sign-in in your browser. If it doesn't open, paste this link into it:\n" + url)
    webbrowser.open(url)
    srv.timeout = 30
    for _ in range(20):  # waits up to 10 minutes
        srv.handle_request()
        if got:
            break
    srv.server_close()
    if not got:
        die("no sign-in after 10 minutes. Run auth again.")
    if "error" in got:
        die(f"sign-in not finished: {got['error']}")
    if got.get("state") != state:
        die("sign-in reply didn't match (state check). Nothing saved; run auth again.")
    tok = call("POST", TOKEN_URL, data={"client_id": cid, "client_secret": sec, "code": got["code"],
                                        "code_verifier": verifier, "grant_type": "authorization_code",
                                        "redirect_uri": redirect})
    if "refresh_token" not in tok:
        die("Google gave no refresh token. Remove the app's access at myaccount.google.com/permissions and run auth again.")
    save_env("YOUTUBE_REFRESH_TOKEN", tok["refresh_token"])
    print("Signed in. YOUTUBE_REFRESH_TOKEN saved in .env.")


def channel(tok):
    items = call("GET", f"{API}/channels", {"part": "snippet", "mine": "true"},
                 headers={"Authorization": f"Bearer {tok}"}).get("items", [])
    return items[0] if items else die("this Google account has no YouTube channel (pick the channel at sign-in).")


def approved(approval_id):
    try:
        with open(APPROVALS) as f:
            for line in f:
                cells = [c.strip() for c in line.split("|")]
                if len(cells) > 2 and cells[1] == approval_id:
                    return "Approved" in cells
    except FileNotFoundError:
        pass
    return False


def upload(tok, video, meta):
    size = os.path.getsize(video)
    _, hdr = call("POST", f"{UPLOAD}/videos", {"uploadType": "resumable", "part": "snippet,status"},
                  data=json.dumps(meta).encode(), want_headers=True, headers={
                      "Authorization": f"Bearer {tok}", "Content-Type": "application/json; charset=UTF-8",
                      "X-Upload-Content-Length": str(size), "X-Upload-Content-Type": "video/*"})
    loc = hdr.get("Location") or die("YouTube gave no upload link.")
    print(f"YT: uploading video ({size // 1_000_000} MB)...")
    with open(video, "rb") as f:
        return call("PUT", loc, data=f, timeout=3600, headers={
            "Authorization": f"Bearer {tok}", "Content-Length": str(size), "Content-Type": "video/*"})


def wait_processed(tok, vid, minutes=15):
    """Wait until YouTube has finished processing the upload. A cover set while it is still processing
    shows on the wide thumbnail but NOT in the Shorts tab / feed (seen 2026-12-05 on 6pkc31o-Qx8)."""
    for i in range(minutes * 4):
        items = call("GET", f"{API}/videos", {"part": "processingDetails,status", "id": vid},
                     headers={"Authorization": f"Bearer {tok}"}).get("items", [])
        if items:
            ps = items[0].get("processingDetails", {}).get("processingStatus")
            if ps == "succeeded" and items[0].get("status", {}).get("uploadStatus") == "processed":
                print("YT: processing done, setting cover.")
                return True
            if ps in ("failed", "terminated"):
                print(f"YT: processing {ps}; setting cover anyway.")
                return False
        if i == 0:
            print("YT: waiting for YouTube to finish processing before setting the cover...")
        time.sleep(15)
    print(f"YT: still processing after {minutes} min; setting cover anyway. Re-run set-cover later if the Shorts tab shows no cover.")
    return False


def set_cover(tok, vid, cover):
    path = cover
    if os.path.getsize(cover) > 2_000_000:
        path = os.path.join(tempfile.mkdtemp(), "cover.jpg")
        subprocess.run(["sips", "-s", "format", "jpeg", "-s", "formatOptions", "85", "-Z", "1920", cover, "--out", path],
                       check=True, capture_output=True)
    ctype = "image/png" if path.lower().endswith(".png") else "image/jpeg"
    with open(path, "rb") as f:
        data = f.read()
    r = None
    for attempt in range(1, 5):  # a just-uploaded video can refuse a thumbnail for a short while
        try:
            r = call("POST", f"{UPLOAD}/thumbnails/set", {"videoId": vid}, data=data,
                     headers={"Authorization": f"Bearer {tok}", "Content-Type": ctype})
        except SystemExit:
            r = None
        if r and r.get("items"):
            break
        if attempt < 4:
            print(f"YT: cover try {attempt} not taken, trying again in 30 s...")
            time.sleep(30)
    if not r or not r.get("items"):
        print(f"YT COVER FAILED for {vid}: YouTube did not take the thumbnail (reason above). "
              f"The video has NO custom cover. Fix it, then run: "
              f"python3 tools/post-youtube.py set-cover --video-id {vid} --cover <cover.png>")
        return False
    print(f"YT: cover set on {vid}.")
    return True


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("auth")
    sub.add_parser("check")
    p = sub.add_parser("post")
    p.add_argument("--approval", required=True)
    p.add_argument("--video", required=True)
    p.add_argument("--title", required=True)
    p.add_argument("--description-file", required=True)
    p.add_argument("--tags", default="")
    p.add_argument("--cover", help="required: the approved thumbnail")
    p.add_argument("--privacy", choices=["public", "unlisted", "private"], default="public")
    p.add_argument("--publish-at", help="ISO time with offset, e.g. 2026-12-01T08:00:00+08:00")
    p.add_argument("--category", default="22", help="22 = People & Blogs")
    n = sub.add_parser("publish-now", help="Make a private/scheduled video on the channel public right now.")
    n.add_argument("--approval", required=True)
    n.add_argument("--video-id", required=True)
    c = sub.add_parser("set-cover", help="Set the thumbnail on a video already on the channel.")
    c.add_argument("--video-id", required=True)
    c.add_argument("--cover", required=True)
    a = ap.parse_args()
    env = load_env()

    if a.cmd == "auth":
        return auth(env)
    tok = access_token(env)
    ch = channel(tok)
    if a.cmd == "check":
        print(f"OK. YouTube channel: {ch['snippet']['title']} ({ch['id']})")
        return
    if a.cmd == "publish-now":
        if not approved(a.approval):
            die(f"{a.approval} isn't marked Approved in brain/10-Office/approvals.md. Nothing changed.")
        H = {"Authorization": f"Bearer {tok}"}
        items = call("GET", f"{API}/videos", {"part": "status", "id": a.video_id}, headers=H).get("items", [])
        cur = items[0]["status"] if items else die(f"video {a.video_id} not found on this channel.")
        st = {k: v for k, v in cur.items() if k in ("embeddable", "license", "publicStatsViewable",
                                                     "selfDeclaredMadeForKids", "containsSyntheticMedia")}
        st["privacyStatus"] = "public"  # leaving out publishAt clears the schedule
        r = call("PUT", f"{API}/videos?part=status", data=json.dumps({"id": a.video_id, "status": st}).encode(),
                 headers={**H, "Content-Type": "application/json"})
        print(f"YT now {r['status'].get('privacyStatus')}: https://youtube.com/shorts/{a.video_id}")
        return
    if a.cmd == "set-cover":
        if not os.path.isfile(a.cover):
            die(f"cover not found: {a.cover}")
        sys.exit(0 if set_cover(tok, a.video_id, a.cover) else 1)

    if not a.cover:
        die("no --cover given. Every YouTube video gets its thumbnail; pass the approved cover.")
    if not approved(a.approval):
        die(f"{a.approval} isn't marked Approved in brain/10-Office/approvals.md. Nothing posted.")
    if not os.path.isfile(a.video):
        die(f"video not found: {a.video}")
    if not os.path.isfile(a.cover):
        die(f"cover not found: {a.cover}")
    if len(a.title) > 100:
        die(f"title is {len(a.title)} characters; YouTube allows 100.")
    status = {"privacyStatus": "private" if a.publish_at else a.privacy, "selfDeclaredMadeForKids": False}
    if a.publish_at:
        status["publishAt"] = a.publish_at
    meta = {"snippet": {"title": a.title, "categoryId": a.category,
                        "description": open(a.description_file, encoding="utf-8").read().strip(),
                        "tags": [t.strip() for t in a.tags.split(",") if t.strip()]},
            "status": status}

    v = upload(tok, a.video, meta)
    vid = v.get("id") or die(f"upload finished but YouTube gave no video id: {json.dumps(v)[:300]}")
    wait_processed(tok, vid)
    cover_ok = set_cover(tok, vid, a.cover)
    got = v.get("status", {}).get("privacyStatus")
    want = status["privacyStatus"]
    print(f"YT posted: https://youtube.com/shorts/{vid} (privacy: {got}{', publishes ' + a.publish_at if a.publish_at else ''})")
    if want != "private" and got == "private":
        print("YT NOTE: YouTube set it to Private, not what was asked. Check it in Studio.")
    if not cover_ok:
        print("YT WARNING: posted WITHOUT its cover (see COVER FAILED above). Not finished until the cover is set.")
        sys.exit(2)


if __name__ == "__main__":
    main()
