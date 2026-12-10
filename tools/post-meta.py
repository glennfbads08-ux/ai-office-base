#!/usr/bin/env python3
"""Post a finished video as a Facebook Reel and an Instagram Reel through Meta's official API (no browser).

Keys: reads META_TOKEN (a System User token from Meta Business Settings) from the office's .env.
Optional: META_PAGE_ID when the token can see more than one Page. Never prints a token.

  python3 tools/post-meta.py check
      Shows which Page and Instagram account the token reaches. Posts nothing.

  python3 tools/post-meta.py post --approval A-002 --video final.mp4 \
      --fb-caption-file fb.txt --ig-caption-file ig.txt [--cover cover.png] [--thumb-offset-ms 99250] [--only fb|ig]
      Posts now. Refuses unless that approval ID is marked Approved in brain/10-Office/approvals.md.
      --fb-as-video posts Facebook as a normal Page video (Reels by API stop at 90 s);
      --fb-schedule 2026-12-01T10:00:00+08:00 schedules Facebook (Reel or --fb-as-video), 10 min to 30 days ahead.
      Instagram always posts now (its API can't schedule), so run --only ig at the posting time.

Standard library only.
"""
import argparse
import json
import mimetypes
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APPROVALS = os.path.join(ROOT, "brain", "10-Office", "approvals.md")
API = "v25.0"
GRAPH = f"https://graph.facebook.com/{API}"
RUPLOAD = "https://rupload.facebook.com"


def load_env():
    env = {}
    try:
        with open(os.path.join(ROOT, ".env")) as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    except FileNotFoundError:
        pass
    return env


def die(msg):
    print(f"STOPPED: {msg}")
    sys.exit(1)


def call(method, url, params=None, data=None, headers=None, timeout=120):
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    if isinstance(data, dict):
        data = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    if method == "GET":  # short internet drops: retry reads (uploads are retried by their callers)
        for n in range(5):
            try:
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    return json.loads(r.read() or b"{}")
            except urllib.error.HTTPError:
                break
            except (urllib.error.URLError, TimeoutError, ConnectionError):
                time.sleep(15 * (n + 1))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            raw = e.read()
            body = json.loads(raw)
            err = body.get("error") or {}
            if not err and isinstance(body.get("debug_info"), dict):
                err = {"message": f"{body['debug_info'].get('type', '')}: {body['debug_info'].get('message', '')}"}
            if not err:
                err = {"message": raw[:300].decode("utf-8", "replace")}
            msg = err.get("error_user_msg") or err.get("message") or str(err)
            msg += f" [code {err.get('code')}, subcode {err.get('error_subcode')}, type {err.get('type')}]"
        except Exception:
            msg = str(e)
        die(f"Meta said: {msg} (HTTP {e.code} on {url.split('?')[0].replace(GRAPH, '')})")


def page_and_ig(token, want_page=None):
    pages = call("GET", f"{GRAPH}/me/accounts", {
        "fields": "id,name,access_token,instagram_business_account{id,username}",
        "access_token": token}).get("data", [])
    if not pages:
        die("the token can't see any Facebook Page. In Business Settings, assign the Page to the System User (full control).")
    if want_page:
        pages = [p for p in pages if p["id"] == want_page] or die(f"META_PAGE_ID {want_page} isn't one of the token's Pages.")
    elif len(pages) > 1:
        names = ", ".join(f"{p['name']} ({p['id']})" for p in pages)
        die(f"the token sees more than one Page: {names}. Add META_PAGE_ID=<id> to .env.")
    return pages[0]


def stream_upload(url, auth_token, path):
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        return call("POST", url, data=f, timeout=1800, headers={
            "Authorization": f"OAuth {auth_token}", "offset": "0", "file_size": str(size),
            "Content-Length": str(size), "Content-Type": "application/octet-stream"})


def multipart(fields, file_field, path):
    b = uuid.uuid4().hex
    parts = []
    for k, v in fields.items():
        parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
    with open(path, "rb") as f:
        parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{file_field}"; filename="{os.path.basename(path)}"\r\n'
                     f"Content-Type: {mime}\r\n\r\n".encode() + f.read() + b"\r\n")
    parts.append(f"--{b}--\r\n".encode())
    return b"".join(parts), {"Content-Type": f"multipart/form-data; boundary={b}"}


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


def post_fb(page, video, caption, cover, when=None):
    """Facebook Reel. when = unix time to schedule (10 min to 30 days ahead); None posts now."""
    tok = page["access_token"]
    start = call("POST", f"{GRAPH}/{page['id']}/video_reels", data={"upload_phase": "start", "access_token": tok})
    vid = start["video_id"]
    print(f"FB: uploading video ({os.path.getsize(video) // 1_000_000} MB)...")
    stream_upload(start.get("upload_url") or f"{RUPLOAD}/video-upload/{API}/{vid}", tok, video)
    if cover:
        try:
            body, hdr = multipart({"is_preferred": "true", "access_token": tok}, "source", cover)
            call("POST", f"{GRAPH}/{vid}/thumbnails", data=body, headers=hdr)
            print("FB: cover set.")
        except SystemExit:
            print("FB: cover not accepted; Facebook will pick a frame. Carrying on.")
    call("POST", f"{GRAPH}/{page['id']}/video_reels", data={
        "upload_phase": "finish", "video_id": vid, "description": caption, "access_token": tok,
        **({"video_state": "SCHEDULED", "scheduled_publish_time": str(int(when))} if when else {"video_state": "PUBLISHED"})})
    for _ in range(60):
        s = call("GET", f"{GRAPH}/{vid}", {"fields": "status,permalink_url", "access_token": tok})
        st = s.get("status", {})
        if st.get("video_status") == "error":
            die(f"Facebook couldn't process the reel: {json.dumps(st)}")
        if when and st.get("processing_phase", {}).get("status") == "complete" and st.get("video_status") != "error":
            return f"video id {vid} (scheduled for {time.strftime('%Y-%m-%d %H:%M', time.localtime(when))}; status {st.get('publishing_phase', {}).get('status')})"
        if st.get("video_status") == "ready" and st.get("publishing_phase", {}).get("status") in (None, "complete"):
            link = s.get("permalink_url", "")
            return link if link.startswith("http") else f"https://www.facebook.com{link}"
        time.sleep(10)
    return f"(still processing; video id {vid}, check the Page)"


def post_fb_video(page, video, caption, cover, when=None):
    """Normal Facebook Page video (any length, unlike Reels' 90 s). when = unix time to schedule (10 min to 30 days ahead)."""
    tok, size = page["access_token"], os.path.getsize(video)
    url = f"{GRAPH}/{page['id']}/videos"
    s = call("POST", url, data={"upload_phase": "start", "file_size": str(size), "access_token": tok})
    sess, vid = s["upload_session_id"], s["video_id"]
    start, end = int(s["start_offset"]), int(s["end_offset"])
    print(f"FB: uploading video ({size // 1_000_000} MB)...")
    with open(video, "rb") as f:
        while start < end:
            f.seek(start)
            data = f.read(end - start)
            b = uuid.uuid4().hex
            body = b"".join(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in
                            {"upload_phase": "transfer", "upload_session_id": sess, "start_offset": str(start), "access_token": tok}.items())
            body += (f'--{b}\r\nContent-Disposition: form-data; name="video_file_chunk"; filename="chunk.mp4"\r\n'
                     f"Content-Type: application/octet-stream\r\n\r\n").encode() + data + f"\r\n--{b}--\r\n".encode()
            r = call("POST", url, data=body, headers={"Content-Type": f"multipart/form-data; boundary={b}"}, timeout=600)
            start, end = int(r["start_offset"]), int(r["end_offset"])
    fin = {"upload_phase": "finish", "upload_session_id": sess, "description": caption, "access_token": tok}
    if when:
        fin.update({"published": "false", "scheduled_publish_time": str(int(when))})
    call("POST", url, data=fin)
    if cover:
        try:
            body, hdr = multipart({"is_preferred": "true", "access_token": tok}, "source", cover)
            call("POST", f"{GRAPH}/{vid}/thumbnails", data=body, headers=hdr)
            print("FB: cover set.")
        except SystemExit:
            print("FB: cover not accepted; Facebook will pick a frame. Carrying on.")
    s = call("GET", f"{GRAPH}/{vid}", {"fields": "permalink_url,scheduled_publish_time,published", "access_token": tok})
    link = s.get("permalink_url", "")
    link = link if link.startswith("http") else f"https://www.facebook.com{link}"
    return f"{link} (scheduled for {time.strftime('%Y-%m-%d %H:%M', time.localtime(when))})" if when else link


def ig_upload(url, tok, path, chunk_mb=0):
    """Instagram resumable upload. chunk_mb=0 sends the whole file in one request; otherwise in pieces using the offset header."""
    size = os.path.getsize(path)
    if not chunk_mb:
        return stream_upload(url, tok, path)
    step, off = chunk_mb * 1_000_000, 0
    with open(path, "rb") as f:
        while off < size:
            f.seek(off)
            data = f.read(step)
            r = call("POST", url, data=data, timeout=900, headers={
                "Authorization": f"OAuth {tok}", "offset": str(off), "file_size": str(size),
                "Content-Length": str(len(data)), "Content-Type": "application/octet-stream"})
            off += len(data)
            print(f"  sent {off // 1_000_000}/{size // 1_000_000} MB {r if off >= size else ''}")
    return r


def ig_upload_and_wait(url, tok, cid, path, chunk_mb=0, tries=3):
    """Upload, then trust the container status, not the upload reply: Instagram often answers
    'ProcessingFailedError' on videos over ~30 s although the upload is fine. Resend to the same
    container (allowed for resumable uploads) when it isn't moving. Returns the final status code."""
    for n in range(1, tries + 1):
        try:
            ig_upload(url, tok, path, chunk_mb)
            print(f"IG: upload accepted (try {n}).")
        except SystemExit:
            print(f"IG: upload reply said failed (try {n}); checking the container anyway...")
        for _ in range(60):  # up to 10 min
            s = call("GET", f"{GRAPH}/{cid}", {"fields": "status_code,status", "access_token": tok})
            code = s.get("status_code")
            if code == "FINISHED":
                return code
            if code in ("ERROR", "EXPIRED"):
                print(f"IG: container {code}: {s.get('status')}")
                break
            time.sleep(10)
        print("IG: not ready; resending the video to the same container.")
    return "ERROR"


def ig_from_fb_video(page, fb_video_id, caption, publish):
    """Instagram fetches the video (and its cover) from the copy already live on the Facebook Page.
    Avoids the upload path that Instagram refuses for videos over ~35 s. publish=False is a test."""
    tok, ig = page["access_token"], page["instagram_business_account"]["id"]
    v = call("GET", f"{GRAPH}/{fb_video_id}", {"fields": "source,length", "access_token": tok})
    src = v.get("source") or die("Facebook gave no video file link for that video.")
    th = call("GET", f"{GRAPH}/{fb_video_id}/thumbnails", {"fields": "uri,is_preferred", "access_token": tok}).get("data", [])
    cover = next((t["uri"] for t in th if t.get("is_preferred")), None)
    print(f"IG: using the Facebook copy ({v.get('length', '?')} s), cover {'= the Facebook cover' if cover else 'not found, Instagram picks a frame'}.")
    data = {"media_type": "REELS", "video_url": src, "caption": caption, "share_to_feed": "true", "access_token": tok}
    if cover:
        data["cover_url"] = cover
    cid = call("POST", f"{GRAPH}/{ig}/media", data=data)["id"]
    for _ in range(90):
        s = call("GET", f"{GRAPH}/{cid}", {"fields": "status_code,status", "access_token": tok})
        if s.get("status_code") == "FINISHED":
            break
        if s.get("status_code") in ("ERROR", "EXPIRED"):
            die(f"Instagram couldn't process it: {s.get('status')}")
        time.sleep(10)
    else:
        die(f"Instagram still processing after 15 min (container {cid}); nothing published.")
    if not publish:
        return f"FINISHED, ready (container {cid}). Not published (test only)."
    mid = call("POST", f"{GRAPH}/{ig}/media_publish", data={"creation_id": cid, "access_token": tok})["id"]
    return call("GET", f"{GRAPH}/{mid}", {"fields": "permalink", "access_token": tok}).get("permalink", f"(media id {mid})")


def fb_cover_url(page, fb_video_id):
    """The cover already set on the live Facebook copy (so Instagram gets the same cover)."""
    th = call("GET", f"{GRAPH}/{fb_video_id}/thumbnails", {"fields": "uri,is_preferred", "access_token": page["access_token"]}).get("data", [])
    return next((t["uri"] for t in th if t.get("is_preferred")), None)


def post_ig(page, video, caption, thumb_ms, cover_url=None):
    """Video must be the Instagram-spec copy (make-ig-copy: keyframe every 2 s, AAC 128k) or longer
    videos fail with ProcessingFailedError. Upload errors are retried against the container (2026-12-02 fix)."""
    tok, ig = page["access_token"], page["instagram_business_account"]["id"]
    data = {"media_type": "REELS", "upload_type": "resumable", "caption": caption,
            "share_to_feed": "true", "access_token": tok}
    if cover_url:
        data["cover_url"] = cover_url
    else:
        data["thumb_offset"] = str(thumb_ms)
    cid = call("POST", f"{GRAPH}/{ig}/media", data=data)["id"]
    print(f"IG: uploading video ({os.path.getsize(video) // 1_000_000} MB), cover {'from Facebook' if cover_url else f'frame {thumb_ms} ms'}...")
    code = ig_upload_and_wait(f"{RUPLOAD}/ig-api-upload/{API}/{cid}", tok, cid, video)
    if code != "FINISHED":
        die(f"Instagram couldn't process the reel (container {cid}); nothing published.")
    mid = call("POST", f"{GRAPH}/{ig}/media_publish", data={"creation_id": cid, "access_token": tok})["id"]
    return call("GET", f"{GRAPH}/{mid}", {"fields": "permalink", "access_token": tok}).get("permalink", f"(media id {mid})")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    t = sub.add_parser("test-ig", help="upload a video to Instagram and wait for processing, but NEVER publish (diagnostic)")
    t.add_argument("--video", required=True)
    t.add_argument("--chunk-mb", type=int, default=0)
    t2 = sub.add_parser("test-ig-from-fb", help="Instagram takes the video from a live Facebook video; NEVER publishes")
    t2.add_argument("--fb-video-id", required=True)
    p = sub.add_parser("post")
    p.add_argument("--approval", required=True)
    p.add_argument("--video", required=True)
    p.add_argument("--fb-caption-file")
    p.add_argument("--ig-caption-file")
    p.add_argument("--cover")
    p.add_argument("--thumb-offset-ms", type=int, default=0)
    p.add_argument("--only", choices=["fb", "ig"])
    p.add_argument("--fb-as-video", action="store_true", help="post to Facebook as a normal video (for videos over 90 s)")
    p.add_argument("--ig-video", help="Instagram-spec copy of the video (default: --video)")
    p.add_argument("--ig-cover-from-fb", help="Facebook video id whose cover Instagram should use")
    p.add_argument("--fb-schedule", help="schedule Facebook (Reel, or normal video with --fb-as-video), e.g. 2026-12-01T10:00:00+08:00")
    a = ap.parse_args()

    env = load_env()
    token = env.get("META_TOKEN") or die("META_TOKEN is missing from .env.")
    page = page_and_ig(token, env.get("META_PAGE_ID"))
    ig = page.get("instagram_business_account")

    if a.cmd == "check":
        print(f"OK. Facebook Page: {page['name']} ({page['id']})")
        print(f"    Instagram: @{ig['username']} ({ig['id']})" if ig else
              "    Instagram: none linked to this Page (or not assigned to the System User).")
        return

    if a.cmd == "test-ig-from-fb":
        print(ig_from_fb_video(page, a.fb_video_id, "test (never published)", publish=False))
        return

    if a.cmd == "test-ig":
        tok, igid = page["access_token"], ig["id"]
        c = call("POST", f"{GRAPH}/{igid}/media", data={"media_type": "REELS", "upload_type": "resumable",
                                                        "caption": "test (never published)", "access_token": tok})
        cid = c["id"]
        print(f"test container {cid}, uploading {os.path.getsize(a.video) // 1_000_000} MB (chunks: {a.chunk_mb or 'none'})...")
        code = ig_upload_and_wait(c.get("uri") or f"{RUPLOAD}/ig-api-upload/{API}/{cid}", tok, cid, a.video, a.chunk_mb)
        print(f"status: {code}. Not published (test only).")
        return

    if not approved(a.approval):
        die(f"{a.approval} isn't marked Approved in brain/10-Office/approvals.md. Nothing posted.")
    if not os.path.isfile(a.video):
        die(f"video not found: {a.video}")
    do_fb, do_ig = a.only in (None, "fb"), a.only in (None, "ig")
    if do_fb and not a.fb_caption_file:
        die("--fb-caption-file is needed for Facebook.")
    if do_ig and not a.ig_caption_file:
        die("--ig-caption-file is needed for Instagram.")
    if do_ig and not ig:
        die("no Instagram account linked to the Page.")
    read = lambda f: open(f, encoding="utf-8").read().strip()

    when = None
    if do_fb and a.fb_schedule:
        from datetime import datetime
        when = datetime.fromisoformat(a.fb_schedule).timestamp()
        if when - time.time() < 600:
            die("Facebook needs a scheduled time at least 10 minutes ahead. Nothing posted.")
    if do_fb and a.fb_as_video:
        print(f"FB {'scheduled' if when else 'posted'}: {post_fb_video(page, a.video, read(a.fb_caption_file), a.cover, when)}")
    elif do_fb:
        print(f"FB {'scheduled' if when else 'posted'}: {post_fb(page, a.video, read(a.fb_caption_file), a.cover, when)}")
    if do_ig:
        cover = fb_cover_url(page, a.ig_cover_from_fb) if a.ig_cover_from_fb else None
        print(f"IG posted: {post_ig(page, a.ig_video or a.video, read(a.ig_caption_file), a.thumb_offset_ms, cover)}")


if __name__ == "__main__":
    main()
