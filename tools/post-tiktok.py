#!/usr/bin/env python3
"""
Post a finished video to the user's TikTok through TikTok's official Content Posting API (Direct Post).

Keys (in the office's .env, never in code): TIKTOK_CLIENT_KEY, TIKTOK_CLIENT_SECRET (from the TikTok
developer app, Sandbox or Production), TIKTOK_REDIRECT_URI and TIKTOK_REFRESH_TOKEN (written by `auth`).
Never prints a key or token.

  python3 tools/post-tiktok.py auth
      One time (and again if TikTok asks): opens TikTok sign-in; the user allows the app.
      TikTok sends you to your hosted callback.html (tools/tiktok-callback/), which hands the code to this script on localhost:8768.
      Saves TIKTOK_REFRESH_TOKEN into .env by itself.

  python3 tools/post-tiktok.py check
      Shows which TikTok account the keys reach and which privacy options TikTok allows right now. Posts nothing.

  python3 tools/post-tiktok.py post --approval A-008 --video final.mp4 --caption-file tiktok.txt
      [--privacy PUBLIC_TO_EVERYONE|SELF_ONLY|...] [--cover-ms 1000] [--no-comments]
      Uploads and posts. Refuses unless that approval ID is marked Approved in brain/10-Office/approvals.md.
      Until TikTok audits the app, TikTok only allows SELF_ONLY (private); the script says so.
      Cover: the API only takes a frame time (--cover-ms), not an image file.

Standard library only.
"""
import argparse
import json
import math
import os
import secrets
import sys
import time
import http.server
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV = os.path.join(ROOT, ".env")
APPROVALS = os.path.join(ROOT, "brain", "10-Office", "approvals.md")
AUTH_URL = "https://www.tiktok.com/v2/auth/authorize/"
API = "https://open.tiktokapis.com/v2"
REDIRECT = ""  # set from TIKTOK_REDIRECT_URI in the key file (your own copy of tools/tiktok-callback/callback.html)
LOCAL_PORT = 8768
SCOPES = "user.info.basic,video.publish"
MB = 1024 * 1024


def die(msg):
    print(f"STOPPED: {msg}", file=sys.stderr)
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


def call(method, url, data=None, headers=None, form=False, raw=None, timeout=120):
    h = dict(headers or {})
    body = raw
    if data is not None:
        if form:
            body = urllib.parse.urlencode(data).encode()
            h["Content-Type"] = "application/x-www-form-urlencoded"
        else:
            body = json.dumps(data).encode()
            h["Content-Type"] = "application/json; charset=UTF-8"
    req = urllib.request.Request(url, data=body, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            txt = r.read()
            return json.loads(txt) if txt else {}
    except urllib.error.HTTPError as e:
        try:
            j = json.loads(e.read())
            err = j.get("error")
            msg = (f"{err.get('code')}: {err.get('message')}" if isinstance(err, dict)
                   else f"{err}: {j.get('error_description', '')}")
        except Exception:
            msg = str(e)
        die(f"TikTok said: {msg} (HTTP {e.code} on {url.split('?')[0]})")


def api_ok(resp, what):
    err = resp.get("error") or {}
    if isinstance(err, dict) and err.get("code") not in (None, "ok"):
        hint = ""
        if err.get("code") == "unaudited_client_can_only_post_to_private_accounts":
            hint = " (TikTok hasn't audited the app yet: only private posts are allowed.)"
        die(f"{what}: TikTok said {err.get('code')}: {err.get('message')}{hint}")
    return resp.get("data", {})


def client(env):
    ck = env.get("TIKTOK_CLIENT_KEY") or die("TIKTOK_CLIENT_KEY is missing from .env.")
    cs = env.get("TIKTOK_CLIENT_SECRET") or die("TIKTOK_CLIENT_SECRET is missing from .env.")
    global REDIRECT
    REDIRECT = env.get("TIKTOK_REDIRECT_URI") or die(
        "TIKTOK_REDIRECT_URI is missing from .env: host tools/tiktok-callback/callback.html (e.g. GitHub Pages) "
        "and put its https link there, the same link as in your TikTok developer app.")
    return ck, cs


def access_token(env):
    """Refresh tokens rotate: save the new one every time."""
    ck, cs = client(env)
    rt = env.get("TIKTOK_REFRESH_TOKEN") or die("not signed in yet. Run: python3 tools/post-tiktok.py auth")
    tok = call("POST", f"{API}/oauth/token/", form=True, data={
        "client_key": ck, "client_secret": cs, "grant_type": "refresh_token", "refresh_token": rt})
    if "access_token" not in tok:
        die(f"TikTok didn't refresh the sign-in ({tok.get('error', 'no token')}). Run auth again.")
    if tok.get("refresh_token") and tok["refresh_token"] != rt:
        save_env("TIKTOK_REFRESH_TOKEN", tok["refresh_token"])
    return tok["access_token"]


def auth(env):
    ck, cs = client(env)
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

    srv = http.server.HTTPServer(("127.0.0.1", LOCAL_PORT), Handler)
    url = AUTH_URL + "?" + urllib.parse.urlencode({
        "client_key": ck, "scope": SCOPES, "response_type": "code",
        "redirect_uri": REDIRECT, "state": state})
    print("Opening TikTok sign-in in your browser. If it doesn't open, paste this link into it:\n" + url)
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
    tok = call("POST", f"{API}/oauth/token/", form=True, data={
        "client_key": ck, "client_secret": cs, "code": got["code"],
        "grant_type": "authorization_code", "redirect_uri": REDIRECT})
    if "refresh_token" not in tok:
        die(f"TikTok gave no refresh token ({tok.get('error', '?')}). Run auth again.")
    save_env("TIKTOK_REFRESH_TOKEN", tok["refresh_token"])
    print(f"Signed in. Scopes: {tok.get('scope', '?')}. TIKTOK_REFRESH_TOKEN saved in .env.")


def creator_info(tok):
    return api_ok(call("POST", f"{API}/post/publish/creator_info/query/", data={},
                       headers={"Authorization": f"Bearer {tok}"}), "creator info")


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


def chunks_for(size):
    """TikTok: chunks 5-64 MB, last one may be up to 128 MB; files under 64 MB go in one piece."""
    if size <= 64 * MB:
        return size, 1
    chunk = 10 * MB
    count = size // chunk  # the remainder rides on the last chunk
    return chunk, count


def post(tok, video, caption, privacy, cover_ms, no_comments, info):
    size = os.path.getsize(video)
    chunk, count = chunks_for(size)
    init = api_ok(call("POST", f"{API}/post/publish/video/init/", headers={"Authorization": f"Bearer {tok}"}, data={
        "post_info": {"title": caption, "privacy_level": privacy,
                      "disable_comment": bool(no_comments or info.get("comment_disabled")),
                      "disable_duet": bool(info.get("duet_disabled")),
                      "disable_stitch": bool(info.get("stitch_disabled")),
                      "video_cover_timestamp_ms": cover_ms},
        "source_info": {"source": "FILE_UPLOAD", "video_size": size,
                        "chunk_size": chunk, "total_chunk_count": count}}), "start upload")
    pid, up = init["publish_id"], init["upload_url"]
    print(f"TT: uploading video ({size // 1_000_000} MB, {count} part{'s' if count > 1 else ''})...")
    with open(video, "rb") as f:
        for i in range(count):
            start = i * chunk
            end = size - 1 if i == count - 1 else start + chunk - 1
            f.seek(start)
            data = f.read(end - start + 1)
            req = urllib.request.Request(up, data=data, method="PUT", headers={
                "Content-Type": "video/mp4", "Content-Length": str(len(data)),
                "Content-Range": f"bytes {start}-{end}/{size}"})
            try:
                urllib.request.urlopen(req, timeout=900).read()
            except urllib.error.HTTPError as e:
                if e.code not in (200, 201, 206):
                    die(f"TikTok refused part {i + 1}/{count} (HTTP {e.code}). Nothing posted.")
    for _ in range(90):  # up to 15 minutes
        s = api_ok(call("POST", f"{API}/post/publish/status/fetch/", data={"publish_id": pid},
                        headers={"Authorization": f"Bearer {tok}"}), "status")
        st = s.get("status")
        if st == "PUBLISH_COMPLETE":
            ids = s.get("publicaly_available_post_id") or s.get("publicly_available_post_id") or []
            return f"posted (publish id {pid}{', post ' + str(ids[0]) if ids else ''})"
        if st == "FAILED":
            die(f"TikTok couldn't post it: {s.get('fail_reason', 'no reason given')} (publish id {pid}).")
        time.sleep(10)
    return f"still processing after 15 min (publish id {pid}); check TikTok Studio."


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("auth")
    sub.add_parser("check")
    p = sub.add_parser("post")
    p.add_argument("--approval", required=True)
    p.add_argument("--video", required=True)
    p.add_argument("--caption-file", required=True)
    p.add_argument("--privacy", default="PUBLIC_TO_EVERYONE")
    p.add_argument("--cover-ms", type=int, default=1000)
    p.add_argument("--no-comments", action="store_true")
    a = ap.parse_args()
    env = load_env()

    if a.cmd == "auth":
        auth(env)
        return

    tok = access_token(env)
    info = creator_info(tok)
    if a.cmd == "check":
        print(f"OK. TikTok account: @{info.get('creator_username', '?')} ({info.get('creator_nickname', '?')})")
        print(f"    Privacy options TikTok allows now: {', '.join(info.get('privacy_level_options', [])) or '?'}")
        print(f"    Max video length: {info.get('max_video_post_duration_sec', '?')} s")
        return

    if not approved(a.approval):
        die(f"{a.approval} isn't marked Approved in brain/10-Office/approvals.md. Nothing posted.")
    if not os.path.isfile(a.video):
        die(f"video not found: {a.video}")
    opts = info.get("privacy_level_options", [])
    if a.privacy not in opts:
        die(f"TikTok won't allow privacy {a.privacy} right now (allowed: {', '.join(opts)}). "
            "Before the audit only SELF_ONLY works. Nothing posted.")
    caption = open(a.caption_file, encoding="utf-8").read().strip()
    print(f"TT {post(tok, a.video, caption, a.privacy, a.cover_ms, a.no_comments, info)}")


if __name__ == "__main__":
    main()
