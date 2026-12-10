#!/usr/bin/env python3
"""Post a finished video to the user's LinkedIn profile through LinkedIn's official API (no browser clicking).

Keys (in the office's .env, never in code): LINKEDIN_CLIENT_ID, LINKEDIN_CLIENT_SECRET (typed by the user into `keys`),
LINKEDIN_ACCESS_TOKEN and LINKEDIN_TOKEN_EXPIRES (written by `auth`). Never prints a key.

  python3 tools/post-linkedin.py keys
      One time, run by the user in the Terminal: asks for the app's Client ID, takes the Client Secret from the
      clipboard (copy it on LinkedIn, press Enter) and saves both. The secret is never shown.

  python3 tools/post-linkedin.py auth
      Opens LinkedIn sign-in in the browser; the user clicks Allow. LinkedIn logins last 60 days, then run this again.

  python3 tools/post-linkedin.py check
      Shows which profile the login reaches and how many days it has left. Posts nothing.

  python3 tools/post-linkedin.py post --approval A-026 --video final.mp4 --caption-file li.txt --cover cover.png \
      [--title "..."] [--visibility PUBLIC|CONNECTIONS] [--dry-run]
      Posts NOW (LinkedIn's API can't schedule; for a set time, use tools/post-timer.py).
      Refuses unless that approval is marked Approved in brain/10-Office/approvals.md AND its row names LinkedIn.
      --dry-run checks the files and caption only: no login, no network, no approval needed.

App setup (developer.linkedin.com): products "Share on LinkedIn" + "Sign In with LinkedIn using OpenID Connect",
redirect URL http://localhost:8769/callback. Docs checked 2026-12-08 (API version 202611).
Standard library only (uses macOS `sips` to turn the cover into a JPEG).
"""
import argparse
import datetime
import getpass
import http.server
import json
import os
import re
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
AUTH_URL = "https://www.linkedin.com/oauth/v2/authorization"
TOKEN_URL = "https://www.linkedin.com/oauth/v2/accessToken"
API = "https://api.linkedin.com"
VERSION = "202611"  # each version works for at least a year; move it up before November 2027
PORT = 8769
REDIRECT = f"http://localhost:{PORT}/callback"
SCOPES = "openid profile w_member_social"
MAX_CAPTION = 3000
MAX_VIDEO = 500_000_000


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


def call(method, url, data=None, headers=None, timeout=120, what="LinkedIn"):
    """Returns (body, headers). Stops with LinkedIn's own message on an error."""
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            try:
                return (json.loads(raw) if raw else {}), r.headers
            except ValueError:
                return {}, r.headers
    except urllib.error.HTTPError as e:
        try:
            j = json.loads(e.read())
            msg = j.get("message") or j.get("error_description") or j.get("error") or str(e)
        except Exception:
            msg = str(e)
        if e.code == 401:
            msg += ". The login may have ended: run python3 tools/post-linkedin.py auth"
        die(f"{what}: {msg} (HTTP {e.code})")
    except (urllib.error.URLError, OSError) as e:
        die(f"{what}: no answer from LinkedIn ({getattr(e, 'reason', e)}).")


def rest_headers(tok):
    return {"Authorization": f"Bearer {tok}", "Linkedin-Version": VERSION,
            "X-Restli-Protocol-Version": "2.0.0", "Content-Type": "application/json"}


def keys(client_id=""):
    if not sys.stdin.isatty():
        die("run this one yourself in the Terminal, so the secret is only typed there.")
    cid = client_id or input("Client ID: ").strip()
    if not cid:
        die("the Client ID is needed. Nothing saved.")
    print("In Chrome, click the copy icon next to 'Primary Client Secret'. Don't paste it here.")
    while True:
        getpass.getpass("Copied it? Click here and press Enter: ")  # hidden, in case the secret gets pasted anyway
        sec = subprocess.run(["pbpaste"], capture_output=True, text=True).stdout.strip()
        if 10 <= len(sec) <= 200 and not re.search(r"\s", sec) and sec != cid and "://" not in sec:
            break
        print("That doesn't look like the secret. Click the copy icon in Chrome again, then come back. (Ctrl-C stops.)")
    print(f"Got it from the clipboard ({len(sec)} characters, not shown).")
    save_env("LINKEDIN_CLIENT_ID", cid)
    save_env("LINKEDIN_CLIENT_SECRET", sec)
    print("Saved. Next: python3 tools/post-linkedin.py auth")


def auth(env):
    cid = env.get("LINKEDIN_CLIENT_ID") or die("no Client ID yet. Run: python3 tools/post-linkedin.py keys")
    sec = env.get("LINKEDIN_CLIENT_SECRET") or die("no Client Secret yet. Run: python3 tools/post-linkedin.py keys")
    state = secrets.token_urlsafe(16)
    got = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
            ok = u.path == "/callback" and q.get("state") == state and ("code" in q or "error" in q)
            if ok:
                got.update(q)
            msg = ("Done. You can close this tab and go back to Claude." if ok and "code" in q
                   else "Not allowed. You can close this tab." if ok else "Waiting...")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(msg.encode())

        def log_message(self, *a):
            pass

    try:
        srv = http.server.HTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:
        die(f"port {PORT} is busy (is another sign-in still open?). Close it and run auth again.")
    url = AUTH_URL + "?" + urllib.parse.urlencode({"response_type": "code", "client_id": cid, "redirect_uri": REDIRECT,
                                                   "state": state, "scope": SCOPES})
    print("Opening LinkedIn sign-in in your browser. If it doesn't open, paste this link into it:\n" + url, flush=True)
    webbrowser.open(url)
    srv.timeout = 5
    end = time.time() + 600
    while not got and time.time() < end:
        srv.handle_request()
    srv.server_close()
    if not got:
        die("no sign-in after 10 minutes. Run auth again.")
    if "error" in got:
        die(f"sign-in not finished: {got.get('error_description') or got['error']}")
    tok, _ = call("POST", TOKEN_URL, what="sign-in", headers={"Content-Type": "application/x-www-form-urlencoded"},
                  data=urllib.parse.urlencode({"grant_type": "authorization_code", "code": got["code"], "client_id": cid,
                                               "client_secret": sec, "redirect_uri": REDIRECT}).encode())
    if not tok.get("access_token"):
        die("LinkedIn gave no login token. Run auth again.")
    expires = int(time.time()) + int(tok.get("expires_in", 0))
    save_env("LINKEDIN_ACCESS_TOKEN", tok["access_token"])
    save_env("LINKEDIN_TOKEN_EXPIRES", str(expires))
    print(f"Signed in. Login saved in .env, good until {datetime.date.fromtimestamp(expires)}.")


def login(env):
    tok = env.get("LINKEDIN_ACCESS_TOKEN") or die("not signed in yet. Run: python3 tools/post-linkedin.py auth")
    try:
        days = (int(env.get("LINKEDIN_TOKEN_EXPIRES", "0")) - time.time()) / 86400
    except ValueError:
        days = 0
    if days <= 0:
        die("the LinkedIn login has ended (it lasts 60 days). Run: python3 tools/post-linkedin.py auth")
    if days < 10:
        print(f"LI NOTE: the LinkedIn login ends in {int(days)} day(s). Ask the user to run: python3 tools/post-linkedin.py auth")
    return tok, int(days)


def profile(tok):
    me, _ = call("GET", f"{API}/v2/userinfo", headers={"Authorization": f"Bearer {tok}"}, what="profile")
    return me if me.get("sub") else die("LinkedIn didn't say whose profile this is. Run auth again.")


def approved(approval_id):
    """The row must be marked Approved and name LinkedIn: a yes for the other platforms isn't a yes for this one."""
    try:
        with open(APPROVALS, encoding="utf-8") as f:
            for line in f:
                cells = [c.strip() for c in line.split("|")]
                if len(cells) > 4 and cells[1] == approval_id:
                    if "Approved" not in cells:
                        die(f"{approval_id} isn't marked Approved in brain/10-Office/approvals.md. Nothing posted.")
                    if "linkedin" not in cells[3].lower():
                        die(f"{approval_id} doesn't name LinkedIn, so the user's yes doesn't cover it. Nothing posted.")
                    return
    except FileNotFoundError:
        pass
    die(f"{approval_id} isn't in brain/10-Office/approvals.md. Nothing posted.")


def little(text):
    """LinkedIn's caption format: reserved characters need a backslash or the text gets cut. Hashtags stay live."""
    text = re.sub(r"([\\|{}@\[\]()<>*_~])", r"\\\1", text)
    return re.sub(r"#(?!\w)", r"\\#", text)


def jpeg_cover(cover):
    path = os.path.join(tempfile.mkdtemp(), "cover.jpg")
    try:
        subprocess.run(["sips", "-s", "format", "jpeg", "-s", "formatOptions", "88", "-Z", "1920", cover, "--out", path],
                       check=True, capture_output=True)
    except (subprocess.CalledProcessError, FileNotFoundError):
        die(f"couldn't read the cover image: {cover}")
    with open(path, "rb") as f:
        return f.read()


def upload(tok, owner, video, cover):
    size = os.path.getsize(video)
    init, _ = call("POST", f"{API}/rest/videos?action=initializeUpload", headers=rest_headers(tok), what="starting the upload",
                   data=json.dumps({"initializeUploadRequest": {"owner": owner, "fileSizeBytes": size,
                                                                "uploadCaptions": False, "uploadThumbnail": True}}).encode())
    v = init.get("value", {})
    if not v.get("video") or not v.get("uploadInstructions"):
        die("LinkedIn gave no upload link. Nothing posted.")
    if not v.get("thumbnailUploadUrl"):
        die("LinkedIn gave no place for the cover. Nothing posted.")
    parts = v["uploadInstructions"]
    print(f"LI: uploading video ({size // 1_000_000} MB, {len(parts)} parts)...", flush=True)
    ids = []
    with open(video, "rb") as f:
        for i, p in enumerate(parts, 1):
            f.seek(p["firstByte"])
            chunk = f.read(p["lastByte"] - p["firstByte"] + 1)
            _, h = call("PUT", p["uploadUrl"], data=chunk, timeout=600, what=f"video part {i}",
                        headers={"Content-Type": "application/octet-stream"})
            ids.append((h.get("ETag") or die(f"video part {i} got no receipt. Nothing posted.")).strip('"'))
    call("PUT", v["thumbnailUploadUrl"], data=cover, timeout=300, what="cover",
         headers={"Content-Type": "application/octet-stream", "media-type-family": "STILLIMAGE"})
    print("LI: cover uploaded.", flush=True)
    call("POST", f"{API}/rest/videos?action=finalizeUpload", headers=rest_headers(tok), what="finishing the upload",
         data=json.dumps({"finalizeUploadRequest": {"video": v["video"], "uploadToken": v.get("uploadToken", ""),
                                                    "uploadedPartIds": ids}}).encode())
    return v["video"]


def wait_ready(tok, urn, minutes=15):
    print("LI: waiting for LinkedIn to process the video...", flush=True)
    url = f"{API}/rest/videos/{urllib.parse.quote(urn, safe='')}"
    for _ in range(minutes * 6):
        v, _ = call("GET", url, headers=rest_headers(tok), what="checking the video (nothing posted)")
        if v.get("status") == "AVAILABLE":
            return
        if v.get("status") == "PROCESSING_FAILED":
            die(f"LinkedIn couldn't process the video: {v.get('processingFailureReason', 'no reason given')}. Nothing posted.")
        time.sleep(10)
    die(f"the video is still processing after {minutes} minutes. Nothing posted.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    k = sub.add_parser("keys")
    k.add_argument("--client-id", default="", help="the app's public Client ID (not the secret)")
    sub.add_parser("auth")
    sub.add_parser("check")
    p = sub.add_parser("post")
    p.add_argument("--approval", required=True)
    p.add_argument("--video", required=True)
    p.add_argument("--caption-file", required=True)
    p.add_argument("--cover", required=True)
    p.add_argument("--title", default="")
    p.add_argument("--visibility", choices=["PUBLIC", "CONNECTIONS"], default="PUBLIC")
    p.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    if a.cmd == "keys":
        return keys(a.client_id)
    env = load_env()
    if a.cmd == "auth":
        return auth(env)
    if a.cmd == "check":
        tok, days = login(env)
        print(f"OK. LinkedIn profile: {profile(tok).get('name', '(no name)')}. Login good for {days} more days.")
        return

    for label, path in (("video", a.video), ("caption file", a.caption_file), ("cover", a.cover)):
        if not os.path.isfile(path):
            die(f"{label} not found: {path}")
    if not a.video.lower().endswith(".mp4"):
        die("LinkedIn takes MP4 only.")
    if os.path.getsize(a.video) > MAX_VIDEO:
        die("the video is over LinkedIn's 500 MB limit.")
    with open(a.caption_file, encoding="utf-8") as f:
        caption = f.read().strip()
    if not caption:
        die("the caption file is empty.")
    if len(caption) > MAX_CAPTION:
        die(f"caption is {len(caption)} characters; LinkedIn allows {MAX_CAPTION}.")
    cover = jpeg_cover(a.cover)
    if a.dry_run:
        print(f"DRY RUN OK: video {os.path.getsize(a.video) // 1_000_000} MB, caption {len(caption)} characters, "
              f"cover {len(cover) // 1000} KB. Nothing sent.")
        return

    approved(a.approval)
    tok, _ = login(env)
    me = profile(tok)
    owner = f"urn:li:person:{me['sub']}"
    print(f"LI: posting to {me.get('name', 'the signed-in profile')}.", flush=True)
    urn = upload(tok, owner, a.video, cover)
    wait_ready(tok, urn)
    media = {"id": urn}
    if a.title:
        media["title"] = a.title
    _, h = call("POST", f"{API}/rest/posts", headers=rest_headers(tok),
                what="publishing (look at the profile before trying again, so it doesn't post twice)",
                data=json.dumps({"author": owner, "commentary": little(caption), "visibility": a.visibility,
                                 "distribution": {"feedDistribution": "MAIN_FEED", "targetEntities": [],
                                                  "thirdPartyDistributionChannels": []},
                                 "content": {"media": media}, "lifecycleState": "PUBLISHED",
                                 "isReshareDisabledByAuthor": False}).encode())
    post = h.get("x-restli-id") or die("LinkedIn took the post but gave no link. Look at the profile before trying again.")
    print(f"LI posted: https://www.linkedin.com/feed/update/{post}/")


if __name__ == "__main__":
    main()
