#!/usr/bin/env python3
"""Runs approved posts at their set time, with no Claude session and nothing to click.

For platforms whose API can't schedule (LinkedIn, Instagram). macOS starts `run` every minute in the background
(~/Library/LaunchAgents/com.aioffice.post-timer.plist). It holds the Mac awake for the hour before a post.

  python3 tools/post-timer.py add --at 2026-12-10T08:00:00+08:00 --platform linkedin --approval A-026 -- \
      --video final.mp4 --caption-file li.txt --cover cover.png
      Queues one post. Everything after -- goes to post-linkedin.py (or post-meta.py --only ig for instagram).
      Refuses unless the approval is Approved and names the platform. Use full paths.
  python3 tools/post-timer.py list                 what is queued and what happened
  python3 tools/post-timer.py cancel --id 3        takes a waiting post out of the line (the record stays)
  python3 tools/post-timer.py test --in 90         queues a connection check only (posts nothing), to test the timer
  python3 tools/post-timer.py install              turns the background job on (safe to run again)

Safety: each job runs once, never twice, even after a crash. Over 2 hours late: not posted, the user gets a notice.
If the video, caption or cover changed since it was queued: not posted. The posting script checks the approval again.
The Mac must be on and logged in (a locked screen is fine). Standard library only.
"""
import argparse
import datetime as dt
import fcntl
import hashlib
import json
import os
import plistlib
import re
import socket
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OFFICE = os.path.join(ROOT, "brain", "10-Office")
APPROVALS = os.path.join(OFFICE, "approvals.md")
QUEUE = os.path.join(OFFICE, "shey", "post-timer.json")
LOCK = os.path.expanduser("~/Library/Caches/com.aioffice.post-timer.lock")
LOG = os.path.expanduser("~/Library/Logs/aioffice-post-timer.log")
LABEL = "com.aioffice.post-timer"
PLIST = os.path.expanduser(f"~/Library/LaunchAgents/{LABEL}.plist")
HOLD = 3600        # keep the Mac awake this long before a post
MAX_LATE = 7200    # later than this: don't post, tell the user
TIMEOUT = 3600
PLATFORMS = {
    "linkedin": ("post-linkedin.py", [], r"linkedin", "api.linkedin.com", ("--video", "--caption-file", "--cover")),
    "instagram": ("post-meta.py", ["--only", "ig"], r"instagram|\bIG\b", "graph.facebook.com", ("--video", "--ig-caption-file")),
}
FILE_FLAGS = ("--video", "--caption-file", "--cover", "--ig-video", "--ig-caption-file")


def die(msg):
    print(f"STOPPED: {msg}")
    sys.exit(1)


class Queue:
    """Opens the queue with a lock, so the background job and a command never write over each other."""
    def __enter__(self):
        self.lock = open(LOCK, "w")
        fcntl.flock(self.lock, fcntl.LOCK_EX)
        self.jobs = []
        if os.path.exists(QUEUE):
            with open(QUEUE, encoding="utf-8") as f:
                self.jobs = json.load(f)  # unreadable queue: stop here rather than start an empty one
        self.before = json.dumps(self.jobs)
        return self

    def __exit__(self, kind, *_):
        if kind is None and json.dumps(self.jobs) != self.before:
            tmp = QUEUE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.jobs, f, indent=1, ensure_ascii=False)
            os.replace(tmp, QUEUE)
        self.lock.close()


def stamp(t=None):
    return dt.datetime.fromtimestamp(t or time.time()).strftime("%Y-%m-%d %I:%M %p")


def due(job):
    return dt.datetime.fromisoformat(job["at"]).timestamp()


def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def notify(text):
    print(f"{stamp()} {text}", flush=True)
    subprocess.run(["osascript", "-e", "on run a", "-e", 'display notification (item 1 of a) with title "AI Office posting" sound name "Glass"',
                    "-e", "end run", text[:220]], capture_output=True)


def check_approval(aid, platform):
    with open(APPROVALS, encoding="utf-8") as f:
        for line in f:
            c = [x.strip() for x in line.split("|")]
            if len(c) > 4 and c[1] == aid:
                if "Approved" not in c:
                    die(f"{aid} isn't marked Approved. Nothing queued.")
                if not re.search(PLATFORMS[platform][2], c[3], re.I if platform == "linkedin" else 0) and platform not in c[3].lower():
                    die(f"{aid} doesn't name {platform}. Nothing queued.")
                return
    die(f"{aid} isn't in approvals.md. Nothing queued.")


def add(a, rest):
    try:
        when = dt.datetime.fromisoformat(a.at)
    except ValueError:
        die("--at must look like 2026-12-10T08:00:00+08:00")
    if when.tzinfo is None:
        die("--at needs the timezone at the end: +08:00")
    if when.timestamp() < time.time():
        die("that time has already passed.")
    if any(x in rest for x in ("--approval", "--only", "--dry-run")):
        die("leave --approval, --only and --dry-run out of the part after --.")
    check_approval(a.approval, a.platform)
    files = {}
    for flag in FILE_FLAGS:
        if flag in rest:
            i = rest.index(flag) + 1
            if i >= len(rest) or not os.path.isfile(rest[i]):
                die(f"file for {flag} not found. Nothing queued.")
            rest[i] = os.path.abspath(rest[i])
            files[rest[i]] = digest(rest[i])
    for flag in PLATFORMS[a.platform][4]:
        if flag not in rest:
            die(f"{flag} is missing after --. Nothing queued.")
    with Queue() as q:
        for j in q.jobs:
            if j["approval"] == a.approval and j["platform"] == a.platform and j["status"] in ("waiting", "running", "posted", "unsure"):
                die(f"{a.approval} on {a.platform} is already there (job {j['id']}, {j['status']}). Nothing queued.")
        jid = max([j["id"] for j in q.jobs], default=0) + 1
        q.jobs.append({"id": jid, "at": a.at, "platform": a.platform, "approval": a.approval, "args": rest,
                       "files": files, "status": "waiting", "result": ""})
    print(f"Queued job {jid}: {a.approval} on {a.platform}, {a.at}.")
    if not running():
        print("WARNING: the background job is off, so this won't post. Run: python3 tools/post-timer.py install")


def execute(job):
    """Returns (status, result). The job is already saved as 'running', so it can't start twice."""
    if job["platform"] == "test":
        cmd, host = [sys.executable, os.path.join(ROOT, "tools", "post-linkedin.py"), "check"], "api.linkedin.com"
    else:
        script, extra, _, host, _ = PLATFORMS[job["platform"]]
        for path, want in job["files"].items():
            if not os.path.isfile(path) or digest(path) != want:
                return "failed", f"not posted: {os.path.basename(path)} changed or is gone since it was queued"
        cmd = [sys.executable, os.path.join(ROOT, "tools", script), "post", "--approval", job["approval"], *extra, *job["args"]]
    for _ in range(30):  # Wi-Fi can take a moment after the Mac wakes
        try:
            socket.create_connection((host, 443), timeout=5).close()
            break
        except OSError:
            time.sleep(10)
    else:
        return "failed", "not posted: no internet"
    try:
        r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=TIMEOUT, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return "unsure", "took over an hour and was stopped; look at the profile before posting again"
    out = (r.stdout + r.stderr).strip()
    print(out, flush=True)
    last = out.splitlines()[-1] if out else "no message"
    if r.returncode == 0:
        return ("tested" if job["platform"] == "test" else "posted"), last
    # A stop that doesn't say "nothing posted" may have come after publishing: never call it safe to retry
    safe = job["platform"] == "test" or "nothing posted" in last.lower()
    return ("failed" if safe else "unsure"), last


def run():
    me = open(LOCK + ".run", "w")
    try:
        fcntl.flock(me, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return  # another run is already on it
    notes = []
    with Queue() as q:
        for j in q.jobs:
            if j["status"] == "running":  # the Mac went off in the middle
                j.update(status="unsure", result="the Mac stopped during this post; look at the profile before posting again")
                notes.append(f"{j['approval']} {j['platform']}: {j['result']}")
    for n in notes:
        notify(n)
    awake = None
    while True:
        job, late = None, []
        with Queue() as q:
            waiting = sorted((j for j in q.jobs if j["status"] == "waiting"), key=due)
            for j in waiting:
                if time.time() - due(j) > MAX_LATE:
                    j.update(status="missed", result=f"not posted: the Mac was off or asleep; noticed {stamp()}")
                    late.append(dict(j))
            waiting = [j for j in waiting if j["status"] == "waiting"]
            if waiting and due(waiting[0]) <= time.time():
                waiting[0].update(status="running", started=stamp())
                job = dict(waiting[0])
            soon = bool(waiting) and due(waiting[0]) - time.time() <= HOLD
        for j in late:
            notify(f"{j['approval']} {j['platform']} was MISSED. Ask the Chief to set a new time.")
        if not soon:
            return
        if awake is None:
            awake = subprocess.Popen(["caffeinate", "-i", "-s", "-w", str(os.getpid())])
        if not job:
            time.sleep(5)
            continue
        print(f"{stamp()} starting job {job['id']} ({job['approval']} {job['platform']})", flush=True)
        try:
            status, result = execute(job)
        except Exception as e:
            status, result = "unsure", f"{type(e).__name__}: {e}"
        with Queue() as q:
            for j in q.jobs:
                if j["id"] == job["id"]:
                    j.update(status=status, result=result, finished=stamp())
        notify(f"{job['approval']} {job['platform']}: {status}. {result}")


def running():
    return subprocess.run(["launchctl", "print", f"gui/{os.getuid()}/{LABEL}"], capture_output=True).returncode == 0


def install():
    with open(PLIST, "wb") as f:
        plistlib.dump({"Label": LABEL, "ProgramArguments": ["/opt/homebrew/bin/python3", os.path.abspath(__file__), "run"],
                       "WorkingDirectory": ROOT, "RunAtLoad": True, "StartInterval": 60,
                       "StandardOutPath": LOG, "StandardErrorPath": LOG}, f)
    dom = f"gui/{os.getuid()}"
    if running():
        subprocess.run(["launchctl", "bootout", f"{dom}/{LABEL}"], capture_output=True)
        time.sleep(2)
    r = subprocess.run(["launchctl", "bootstrap", dom, PLIST], capture_output=True, text=True)
    print("Background job is on." if running() else f"STOPPED: couldn't turn it on: {r.stderr.strip()}")


def main():
    argv = sys.argv[1:]
    rest = []
    if "--" in argv:
        i = argv.index("--")
        argv, rest = argv[:i], argv[i + 1:]
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("add")
    p.add_argument("--at", required=True)
    p.add_argument("--platform", required=True, choices=sorted(PLATFORMS))
    p.add_argument("--approval", required=True)
    c = sub.add_parser("cancel")
    c.add_argument("--id", type=int, required=True)
    t = sub.add_parser("test")
    t.add_argument("--in", dest="secs", type=int, default=90)
    for name in ("list", "run", "install"):
        sub.add_parser(name)
    a = ap.parse_args(argv)
    if a.cmd == "add":
        add(a, rest)
    elif a.cmd == "run":
        run()
    elif a.cmd == "install":
        install()
    elif a.cmd == "test":
        at = dt.datetime.fromtimestamp(time.time() + a.secs).astimezone().isoformat(timespec="seconds")
        with Queue() as q:
            jid = max([j["id"] for j in q.jobs], default=0) + 1
            q.jobs.append({"id": jid, "at": at, "platform": "test", "approval": "TEST", "args": [], "files": {}, "status": "waiting", "result": ""})
        print(f"Queued test job {jid} for {at}. It only checks the LinkedIn connection.")
    elif a.cmd == "cancel":
        with Queue() as q:
            j = next((j for j in q.jobs if j["id"] == a.id), None) or die(f"no job {a.id}.")
            if j["status"] != "waiting":
                die(f"job {a.id} is {j['status']}, not waiting.")
            j.update(status="cancelled", result=f"cancelled {stamp()}")
        print(f"Job {a.id} cancelled.")
    else:
        print("Background job: " + ("on" if running() else "OFF (run: python3 tools/post-timer.py install)"))
        with Queue() as q:
            for j in q.jobs:
                print(f"{j['id']}. {j['at']}  {j['approval']} {j['platform']}  {j['status']}  {j['result']}")


if __name__ == "__main__":
    main()
