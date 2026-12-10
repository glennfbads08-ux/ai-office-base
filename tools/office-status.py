#!/usr/bin/env python3
"""Office status for the Automation panel (office/flow.html).

Reads the brain (state pages, board, approvals) and the team list in
office/index.html, and builds one small JSON the panel shows.

  python3 tools/office-status.py          writes office/status.json + status.js once
                                          (status.js lets the panel work opened as a file)
  python3 tools/office-status.py --serve  serves office/ on http://localhost:8765
                                          with a live /status.json (always fresh)
                                          and POST /upload: a video dropped on the office
                                          page is saved to video-studio/raw-media/
                                          (or $RAW_MEDIA) and noted in brain/08-Inbox/new-videos.md
                                          GET /media?p=<path>: a cover image or a video from video-studio/video-projects
                                          (videos stream with Range, so they play and seek in the page)
                                          POST /decision: the user's own time change or yes on a Shey post,
                                          saved to brain/10-Office/shey/decisions.json (+ a line in decisions.md)

Each agent also gets "work": its real deliverables (Tom's cover images, Maria's
captions and hashtags, Shey's posting times) read from its room in brain/10-Office/.
Only reads the brain, apart from those notes. No keys, no internet.
Listens on this Mac only (127.0.0.1). With --lan it also answers phones and computers on the home
Wi-Fi (private addresses like 192.168.x.x only; anything else is refused), e.g. http://<your-mac-name>.local:8767
"""
import json
import os
import re
import sys
from datetime import datetime
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent.parent
OFFICE = ROOT / "office"
BRAIN = ROOT / "brain"
OFF = BRAIN / "10-Office"
DATE = re.compile(r"(\d{4}-\d{2}-\d{2})")
STUDIO = Path(os.environ.get("VIDEO_STUDIO") or ROOT.parent / "video-studio")
RAW = Path(os.environ.get("RAW_MEDIA") or STUDIO / "raw-media")
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".mts"}
PROJECTS = STUDIO / "video-projects"
TZ_NAME = os.environ.get("OFFICE_TZ", "Asia/Manila")
IMAGE_EXT = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
PLAY_EXT = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm"}
DECISIONS = OFF / "shey" / "decisions.json"


def read(p):
    try:
        return Path(p).read_text(encoding="utf-8")
    except OSError:
        return ""


def team_block():
    m = re.search(r'<script id="team" type="application/json">(.*?)</script>', read(OFFICE / "index.html"), re.S)
    try:
        return json.loads(m.group(1)) if m else {}
    except ValueError:
        return {}


def live_waiting():
    """Work waiting for the user's go (a dropped video not started yet), from office/live.json. Kept 24 hours."""
    try:
        d = json.loads(read(OFFICE / "live.json") or "{}").get("waiting") or {}
    except ValueError:
        return {}
    out = {}
    for k, v in d.items():
        try:
            if (datetime.now() - datetime.fromisoformat(v.get("since"))).total_seconds() < 24 * 3600:
                out[k] = v
        except (TypeError, ValueError):
            pass
    return out


def live_now():
    """Who is working right now (office/live.json, kept by tools/office-live.py hooks). Entries over 3 hours old are ignored."""
    try:
        d = json.loads(read(OFFICE / "live.json") or "{}").get("agents") or {}
    except ValueError:
        return {}
    out = {}
    for k, v in d.items():
        try:
            if (datetime.now() - datetime.fromisoformat(v.get("seen") or v.get("since"))).total_seconds() < 3 * 3600:
                out[k] = v
        except (TypeError, ValueError):
            pass
    return out


def team():
    """The working agents (the CEO character, "ceo": true, is the user and has no tasks;
    "staff": true characters such as the receptionist are visual only and are never tracked)."""
    return [a for a in team_block().get("agents", []) if not a.get("ceo") and not a.get("staff")]


def sections(md):
    """'## Heading' -> list of non-empty lines under it."""
    out, cur = {}, None
    for line in md.splitlines():
        if line.startswith("## "):
            cur = line[3:].strip().lower()
            out[cur] = []
        elif cur and line.strip():
            out[cur].append(line.strip())
    return out


def clean(s):
    s = re.sub(r"^[-*]\s+", "", s.strip())
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)  # [text](link) -> text
    return s.replace("`", "").replace("**", "")


def index_rows():
    """Agent id -> status line from state/INDEX.md."""
    rows = {}
    for line in read(OFF / "state" / "INDEX.md").splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) < 3:
            continue
        m = re.search(r"agent-([a-z0-9-]+)\.md", cells[0])
        if m:
            rows[m.group(1)] = clean(cells[-1])
        elif "(built in)" in cells[0]:
            rows["chief-of-staff"] = clean(cells[-1])
    return rows


def board():
    b = sections(read(OFF / "board.md"))
    return {k: [clean(x) for x in b.get(k, []) if x.startswith(("-", "*"))] for k in ("running", "waiting on the user", "done")}


def approvals():
    out = []
    for line in read(OFF / "approvals.md").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 4 and re.match(r"A-\d+", cells[0]):
            what = clean(cells[2])
            out.append({"id": cells[0], "date": cells[1], "what": what[:160] + ("…" if len(what) > 160 else ""), "status": cells[3] or "Pending"})
    return out


def first(lines):
    for x in lines:
        x = clean(x)
        if x:
            return x
    return ""


# ---------- deliverables: what each agent actually made ----------

def front(md):
    """Frontmatter key: value pairs + the body after it."""
    m = re.match(r"---\n(.*?)\n---\n?", md, re.S)
    if not m:
        return {}, md
    meta = {}
    for line in m.group(1).splitlines():
        k, _, v = line.partition(":")
        if v:
            meta[k.strip()] = v.strip().strip('"')
    return meta, md[m.end():]


def blocks(body, level="## "):
    """Split markdown into [(heading, raw text)] at the given heading level, keeping blank lines."""
    out, head, buf = [], "", []
    for line in body.splitlines():
        if line.startswith(level):
            out.append((head, "\n".join(buf).strip("\n")))
            head, buf = line[len(level):].strip(), []
        else:
            buf.append(line)
    out.append((head, "\n".join(buf).strip("\n")))
    return out


def notes(aid):
    """The agent's dated job notes in its room, newest first."""
    room = OFF / aid
    out = []
    for f in sorted(room.glob("*.md"), key=lambda f: (f.name[:10], f.stat().st_mtime), reverse=True):
        if not DATE.match(f.name):
            continue
        md = read(f)
        meta, body = front(md)
        h1 = re.search(r"^# (.+)$", body, re.M)
        out.append({"file": f"10-Office/{aid}/{f.name}", "date": f.name[:10], "slug": f.name[11:-3],
                    "title": clean(meta.get("title") or (h1.group(1) if h1 else f.name[11:-3])),
                    "status": clean(meta.get("status", "")), "meta": meta, "body": body, "raw": md[:30000]})
    return out


def project_of(text):
    m = re.search(r"/video-projects/([^/\s`]+)/", text)
    return m.group(1) if m else ""


def video_of(text):
    m = re.search(r"(/[^\s`]*?/video-projects/[^\s`]+?\.(?:mp4|mov|m4v))", text)
    return m.group(1) if m else ""


def user_cover(project):
    """Which cover the user picked for this video: from Shey's package, else Maria's 'Your pick'."""
    for aid in ("shey", "maria"):
        for n in notes(aid):
            if project_of(n["raw"]) != project:
                continue
            for head, txt in blocks(n["body"]):
                if aid == "shey" or "your pick" in head.lower():
                    m = re.search(r"thumbnails/([\w.-]+\.(?:png|jpe?g|webp))", txt if aid == "maria" else n["body"])
                    if m:
                        return m.group(1)
    return ""


def tom_work():
    jobs = []
    for n in notes("tom"):
        proj = project_of(n["raw"])
        folder = PROJECTS / proj if proj else None
        covers = []
        for line in n["body"].splitlines():
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) >= 3 and re.fullmatch(r"[A-Z]", cells[0]) and re.search(r"\.(png|jpe?g|webp)$", cells[1]):
                path = str(folder / cells[1]) if folder else ""
                covers.append({"id": cells[0], "file": Path(cells[1]).name, "path": path,
                               "exists": bool(path) and Path(path).exists(),
                               "frame": clean(cells[2]), "hook": clean(cells[3]) if len(cells) > 3 else "",
                               "why": clean(cells[4]) if len(cells) > 4 else ""})
        if not covers and folder and (folder / "thumbnails").is_dir():  # no table: show what's in the folder
            for f in sorted((folder / "thumbnails").iterdir()):
                if f.suffix.lower() in IMAGE_EXT:
                    covers.append({"id": f.stem[-1:].upper(), "file": f.name, "path": str(f), "exists": True, "frame": "", "hook": "", "why": ""})
        pick = re.search(r"\*\*My pick:\s*([A-Z])", n["body"])
        g = user_cover(proj)
        jobs.append({"file": n["file"], "date": n["date"], "title": n["title"], "video": video_of(n["raw"]), "project": proj,
                     "covers": covers, "tom_pick": pick.group(1) if pick else "",
                     "user_pick": next((c["id"] for c in covers if c["file"] == g), ""), "raw": n["raw"]})
    return {"kind": "covers", "jobs": jobs}


def jason_work():
    """Jason's edited videos: per job, the final first, then the drafts, from the project's renders/ folder."""
    jobs = []
    for n in notes("jason"):
        proj = project_of(n["raw"])
        renders = PROJECTS / proj / "renders" if proj else None
        vids = []
        if renders and renders.is_dir():
            for f in renders.iterdir():
                stem = f.stem.lower()
                if f.suffix.lower() not in PLAY_EXT or stem.endswith("-video") or stem.startswith("."):
                    continue  # *-video.mp4 = silent picture-only step before the sound mix
                if stem == "final":
                    label, order = "Final", 0
                elif stem.startswith("final"):
                    label, order = "Final (" + stem[5:].strip("-_ ").upper() + " copy)", 1
                elif re.fullmatch(r"draft-?\d+", stem):
                    num = int(re.sub(r"\D", "", stem))
                    label, order = f"Draft {num}", 100 - num
                else:
                    label, order = f.stem, 200
                vids.append({"label": label, "file": f.name, "path": str(f), "mb": round(f.stat().st_size / 1e6, 1), "order": order})
        vids.sort(key=lambda v: (v["order"], v["file"]))
        jobs.append({"file": n["file"], "date": n["date"], "title": n["title"], "project": proj,
                     "video": video_of(n["raw"]), "videos": vids,
                     "final": any(v["order"] == 0 for v in vids),
                     "status": "Not for posting" if "not for posting" in n["raw"].lower() else "",
                     "raw": n["raw"]})
    return {"kind": "videos", "jobs": jobs}


def until_notes(txt):
    """Caption text: stop at the first note line ('(12 hashtags…', '**Instagram note' …)."""
    keep = []
    for line in txt.splitlines():
        if re.match(r"\s*(\(|\*\*|---)", line):
            break
        keep.append(line)
    return "\n".join(keep).strip()


def tags_in(txt):
    return re.findall(r"#[\w]+", txt)


def maria_work():
    jobs = []
    for n in notes("maria"):
        hooks, posts, pick = [], [], ""
        for head, txt in blocks(n["body"]):
            h = head.lower()
            if h.startswith("pick a hook"):
                for m in re.finditer(r"^-\s*\*\*(Hook [A-Z])[^*]*\*\*\s*(.+)$", txt, re.M):
                    hooks.append({"id": m.group(1), "text": clean(m.group(2))})
            elif "your pick" in h:
                pick = "\n".join(clean(x) for x in txt.splitlines() if x.strip())
            elif "youtube" in h:
                t = re.search(r"\*\*Title[^*]*\*\*\s*(.+)", txt)
                alt = re.search(r"Alt title[^:]*:\s*(.+)", txt)
                d = re.search(r"\*\*Description:\*\*\s*\n(.*?)(?=\n\*\*Tags|\Z)", txt, re.S)
                tg = re.search(r"\*\*Tags[^*]*\*\*\s*(.+)", txt)
                desc = (d.group(1).strip() if d else "")
                posts.append({"platform": "YouTube Shorts", "title": clean(t.group(1)) if t else "", "alt_title": clean(alt.group(1)) if alt else "",
                              "caption": desc, "hashtags": tags_in(desc), "tags": [x.strip() for x in tg.group(1).split(",")] if tg else []})
            elif "facebook" in h or "instagram" in h:
                cap = until_notes(txt)
                posts.append({"platform": "Facebook", "caption": cap, "hashtags": tags_in(cap)})
                ig = re.search(r"Use this set on IG:\s*(.+)", txt)
                if "instagram" in h:
                    igtags = tags_in(ig.group(1)) if ig else tags_in(cap)
                    body = re.sub(r"(\n\s*#[\w]+(?:\s+#[\w]+)*\s*)$", "", cap).rstrip()
                    posts.append({"platform": "Instagram", "caption": body + "\n\n" + " ".join(igtags), "hashtags": igtags})
            elif "tiktok" in h:
                cap = until_notes(txt)
                posts.append({"platform": "TikTok", "caption": cap, "hashtags": tags_in(cap)})
            elif "linkedin" in h:
                cap = until_notes(txt)
                posts.append({"platform": "LinkedIn", "caption": cap, "hashtags": tags_in(cap)})
        jobs.append({"file": n["file"], "date": n["date"], "title": n["title"], "status": n["status"],
                     "video": n["meta"].get("video", "") or video_of(n["raw"]), "project": project_of(n["raw"]),
                     "hooks": hooks, "posts": posts, "user_pick": pick, "raw": n["raw"]})
    return {"kind": "captions", "jobs": jobs}


def decisions():
    try:
        return json.loads(read(DECISIONS) or "{}")
    except ValueError:
        return {}


def shey_work():
    jobs, dec = [], decisions()
    for n in notes("shey"):
        tz = n["meta"].get("timezone", TZ_NAME)
        cover = re.search(r"\*\*Cover[^*]*\*\*\s*(\S+\.(?:png|jpe?g|webp))", n["body"])
        posts = []
        for head, txt in blocks(n["body"]):
            m = re.match(r"\d+\.\s*(.+)", head)
            if not m:
                continue
            name = m.group(1)
            plat = next((p for p in ("Facebook", "Instagram", "TikTok", "YouTube", "LinkedIn") if p.lower() in name.lower()), name)
            when = re.search(r"\*\*When:\*\*\s*(.+)", txt)
            alts = re.search(r"\*\*(?:Other good times|Also good|Alternatives?):\*\*\s*(.+)", txt)
            codes = re.findall(r"```[^\n]*\n(.*?)```", txt, re.S)
            title = ""
            if "youtube" in plat.lower() and len(codes) >= 2:
                title, cap = codes[0].strip(), codes[1].strip()
            else:
                cap = codes[0].strip() if codes else ""
            key = f'{n["file"]}#{plat}'
            posts.append({"key": key, "platform": plat, "where": name, "when": clean(when.group(1)) if when else "",
                          "alternatives": [clean(x) for x in re.split(r";|\s\|\s", alts.group(1))] if alts else [],
                          "title": title, "caption": cap, "hashtags": tags_in(cap), "decision": dec.get(key, {})})
        timing = next((t for h, t in blocks(n["body"]) if h.lower().startswith("timing")), "")
        jobs.append({"file": n["file"], "date": n["date"], "title": n["title"], "status": n["status"], "timezone": tz,
                     "video": video_of(n["raw"]), "project": project_of(n["raw"]), "cover": cover.group(1) if cover else "",
                     "timing": " ".join(clean(x) for x in timing.splitlines() if x.strip()), "posts": posts, "raw": n["raw"]})
    return {"kind": "schedule", "jobs": jobs}


def generic_work(aid):
    return {"kind": "notes", "jobs": [{"file": n["file"], "date": n["date"], "title": n["title"], "status": n["status"],
                                       "video": video_of(n["raw"]), "raw": n["raw"]} for n in notes(aid)]}


def work(aid):
    try:
        return {"tom": tom_work, "maria": maria_work, "shey": shey_work, "jason": jason_work}.get(aid, lambda: generic_work(aid))()
    except Exception as e:  # a strange note must never break the whole panel
        return {"kind": "error", "error": str(e), "jobs": []}


def build():
    agents = team()
    rows = index_rows()
    bd = board()
    apps = approvals()
    pending = [a for a in apps if a["status"].lower() == "pending"]
    log = []
    status = {}
    live = live_now()
    queued = live_waiting()

    for a in agents:
        aid, name = a.get("id"), a.get("name", "")
        short = name.split(" - ")[0].split()[0].lower() if name else aid
        page = read(OFF / "state" / f"agent-{aid}.md")
        sec = sections(page)
        upd = re.search(r"^updated:\s*(\S+)", page, re.M)
        line = rows.get(aid, "")
        waiting = [clean(x) for x in sec.get("open / waiting on", []) if clean(x) and not clean(x).lower().startswith("nothing")]
        mentions = lambda s: re.search(rf"\b({re.escape(aid)}|{re.escape(short)})\b", s, re.I)
        run = [r for r in bd["running"] if mentions(r)]
        if aid in live or a.get("busy") or (run and not all("waiting" in r.lower() for r in run)):
            mood = "working"
        elif aid in queued or waiting or any(mentions(w) for w in bd["waiting on the user"]):
            mood = "waiting"
        else:
            mood = "ready"
        room = OFF / ("" if a.get("chief") else aid)
        jobs = 0 if a.get("chief") else sum(1 for f in room.glob("*.md") if DATE.match(f.name))
        status[aid] = {
            "mood": mood,
            "task": (live.get(aid) or {}).get("task", ""),
            "queued": "" if aid in live else (queued.get(aid) or {}).get("task", ""),
            "line": line or first(sec.get("status", [])) or "No state page yet.",
            "next": first(sec.get("next step", [])),
            "waiting": waiting[:3],
            "jobs": jobs,
            "updated": upd.group(1) if upd else "",
            "page": read(OFF / "state" / f"agent-{aid}.md")[:20000],
            "work": {"kind": "none", "jobs": []} if a.get("chief") else work(aid),
        }
        for key in ("decided", "log"):
            for x in sec.get(key, []):
                m = DATE.search(x)
                if m and x.lstrip().startswith(("-", "*")):
                    text = clean(x)
                    text = re.sub(r"^\d{4}-\d{2}-\d{2}\s*[—–:-]*\s*", "", text)
                    log.append({"date": m.group(1), "who": aid, "text": text})

    if "chief-of-staff" in status and pending:
        status["chief-of-staff"]["mood"] = "waiting"
    for x in bd["done"]:
        m = DATE.search(x)
        if m:
            log.append({"date": m.group(1), "who": "chief-of-staff", "text": re.sub(r"^\d{4}-\d{2}-\d{2}\s*", "", x)})

    seen, uniq = set(), []
    for e in sorted(log, key=lambda e: e["date"], reverse=True):
        k = (e["who"], e["text"])
        if k not in seen:
            seen.add(k)
            uniq.append(e)

    return {
        "generated": datetime.now().isoformat(timespec="seconds"),
        "team": team_block(),
        "agents": status,
        "approvals": apps,
        "pending": len(pending),
        "board": bd,
        "log": uniq[:25],
    }


class Handler(SimpleHTTPRequestHandler):
    def end_headers(self):
        # Pages and scripts always fresh, so a change to the office shows on the next reload (no stale copy).
        if self.path.split("?")[0].endswith((".html", ".js", "/")):
            self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def do_GET(self):
        if self.path.split("?")[0] == "/status.json":
            body = json.dumps(build(), ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.split("?")[0] == "/live.json":
            body = json.dumps({"agents": live_now(), "waiting": live_waiting()}, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.split("?")[0] == "/media":
            return self.media()
        super().do_GET()

    def media(self):
        """One cover image or one video from video-studio/video-projects (nothing else). Videos honour Range so they can seek."""
        from urllib.parse import parse_qs, urlparse
        p = (parse_qs(urlparse(self.path).query).get("p") or [""])[0]
        try:
            f = Path(p).resolve(strict=True)
            f.relative_to(PROJECTS.resolve())
        except (OSError, ValueError):
            return self.reply(404, {"error": "Not found."})
        kind = IMAGE_EXT.get(f.suffix.lower()) or PLAY_EXT.get(f.suffix.lower())
        if not kind or not f.is_file():
            return self.reply(404, {"error": "Images and videos only."})
        size = f.stat().st_size
        start, end = 0, size - 1
        rng = re.match(r"bytes=(\d*)-(\d*)$", self.headers.get("Range", "").strip())
        if rng and (rng.group(1) or rng.group(2)):
            if rng.group(1):
                start = int(rng.group(1))
                end = min(int(rng.group(2)), size - 1) if rng.group(2) else size - 1
            else:  # last N bytes
                start = max(0, size - int(rng.group(2)))
            if start > end or start >= size:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "max-age=60")
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        try:
            with open(f, "rb") as fh:
                fh.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = fh.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the player stopped this request (seek or pause); normal

    def own_page(self):
        host = self.headers.get("Host", "")
        origin = self.headers.get("Origin", "")
        return origin in (f"http://{host}", f"http://localhost:{self.server.server_port}", f"http://127.0.0.1:{self.server.server_port}")

    def decision(self):
        """the user's own time change or yes for one of Shey's posts. Saved only; nothing is posted here."""
        if not self.own_page():
            return self.reply(403, {"error": "Only the office page can save decisions."})
        try:
            n = int(self.headers.get("Content-Length", "0"))
            d = json.loads(self.rfile.read(min(n, 20000)) or b"{}")
        except ValueError:
            return self.reply(400, {"error": "Bad request."})
        key = str(d.get("key", ""))[:300]
        if not re.match(r"10-Office/shey/[\w.-]+\.md#[\w ]+$", key):
            return self.reply(400, {"error": "Unknown post."})
        rec = {"time": str(d.get("time", ""))[:40], "approved": bool(d.get("approved")),
               "saved": datetime.now().isoformat(timespec="seconds")}
        if d.get("clear"):
            rec = None
        all_ = decisions()
        if rec:
            all_[key] = rec
        else:
            all_.pop(key, None)
        DECISIONS.parent.mkdir(parents=True, exist_ok=True)
        DECISIONS.write_text(json.dumps(all_, indent=1, ensure_ascii=False), encoding="utf-8")
        note = DECISIONS.with_name("decisions.md")
        if not note.exists():
            note.write_text("# the user's decisions from the Automation panel\n\nTimes the user set and posts he approved on the panel. Newest last. "
                            "Nothing is posted from the panel: the Chief applies these to approvals.md and runs Shey.\n\n", encoding="utf-8")
        what = "cleared" if not rec else ("APPROVED" if rec["approved"] else "time set") + (f" for {rec['time']} ({TZ_NAME})" if rec["time"] else " as Shey suggested")
        with open(note, "a", encoding="utf-8") as f:
            f.write(f"- {datetime.now():%Y-%m-%d %H:%M} — `{key}`: {what}\n")
        self.reply(200, {"ok": True, "decision": rec})

    def do_POST(self):
        """Save one dropped video into RAW, or one Shey decision. Only from this office's own page."""
        if self.path.split("?")[0] == "/decision":
            return self.decision()
        if self.path.split("?")[0] != "/upload":
            return self.reply(404, {"error": "Not here."})
        if not self.own_page():
            return self.reply(403, {"error": "Only the office page can send videos."})
        name = re.sub(r"[^\w.\- ]+", "-", Path(unquote(self.headers.get("X-File-Name", ""))).name).strip(" .-")
        ext = Path(name).suffix.lower()
        if not name or ext not in VIDEO_EXT:
            return self.reply(415, {"error": "Video files only (" + ", ".join(sorted(VIDEO_EXT)) + ")."})
        try:
            left = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return self.reply(411, {"error": "No file size given."})
        RAW.mkdir(parents=True, exist_ok=True)
        dest, n = RAW / name, 2
        while dest.exists():  # never overwrite footage
            dest, n = RAW / f"{Path(name).stem}-{n}{ext}", n + 1
        part = dest.with_name(dest.name + ".part")
        try:
            with open(part, "wb") as f:
                while left > 0:
                    chunk = self.rfile.read(min(left, 1 << 20))
                    if not chunk:
                        raise OSError("upload cut off")
                    f.write(chunk)
                    left -= len(chunk)
            part.rename(dest)
        except OSError as e:
            part.unlink(missing_ok=True)
            return self.reply(500, {"error": f"Could not save it: {e}"})
        note = BRAIN / "08-Inbox" / "new-videos.md"
        try:
            if not note.exists():
                note.write_text("# New videos\n\nVideos dropped on the office page. Newest last. Jason edits them after the user's yes.\n\n", encoding="utf-8")
            with open(note, "a", encoding="utf-8") as f:
                f.write(f"- {datetime.now():%Y-%m-%d %H:%M} — `{dest}`\n")
        except OSError:
            pass
        try:  # show it on both pages: the start agent (Jason) has a new video waiting for the user's go
            starter = next((a["id"] for a in team() if a.get("start")), "")
            if starter:
                import subprocess
                subprocess.run([sys.executable, str(ROOT / "tools" / "office-live.py"), "queue", starter, f"New video: {dest.name}"], timeout=10, capture_output=True)
        except Exception:
            pass
        print(f"Saved video: {dest}", flush=True)
        self.reply(200, {"saved": dest.name, "path": str(dest)})

    def reply(self, code, data):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class HomeServer(ThreadingHTTPServer):
    """Answers only this Mac and devices on the home network (private IPs). Never the open internet."""
    def verify_request(self, request, client_address):
        import ipaddress
        try:
            ip = ipaddress.ip_address(client_address[0])
            ip = getattr(ip, "ipv4_mapped", None) or ip
            return ip.is_loopback or (ip.is_private and not ip.is_global)
        except ValueError:
            return False


def main():
    if "--serve" in sys.argv:
        port = int(os.environ.get("PORT") or (sys.argv[sys.argv.index("--port") + 1] if "--port" in sys.argv else 8765))
        host = "0.0.0.0" if "--lan" in sys.argv else "127.0.0.1"
        srv = HomeServer((host, port), partial(Handler, directory=str(OFFICE)))
        print(f"Office on http://localhost:{port}  (Automation panel: /flow.html)\nDrop videos on the page; they go to {RAW}", flush=True)
        srv.serve_forever()
    else:
        data = json.dumps(build(), ensure_ascii=False, indent=1)
        (OFFICE / "status.json").write_text(data, encoding="utf-8")
        # status.js: the same data as a script, so the panel also works opened as a file (no server).
        (OFFICE / "status.js").write_text("window.OFFICE_STATUS = " + data.replace("</", "<\\/") + ";\n", encoding="utf-8")
        print(f"Wrote {OFFICE / 'status.json'} and status.js")


if __name__ == "__main__":
    main()
