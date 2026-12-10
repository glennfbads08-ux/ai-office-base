#!/usr/bin/env python3
"""Who is working right now, for the live office (office/index.html and flow.html).

Writes office/live.json: {"agents": {"tom": {"task": "...", "since": "...", "seen": "..."}}, "updated": "..."}.
An agent listed there walks to its desk in the office; once it drops off, it goes back to the rec room.

Two ways to use it:
  As a Claude Code hook (see .claude/settings.json). It reads the hook's JSON on stdin:
    PreToolUse on Agent/Task  -> that agent starts (its task = the call's description)
    SubagentStart             -> that agent starts
    SubagentStop              -> that agent is done
    UserPromptSubmit          -> the Chief starts (working on your message)
    Stop                      -> the Chief is done
  By hand (when the Chief does an agent's job itself, or to fix the view):
    python3 tools/office-live.py work tom "Reel 4 thumbnails"
    python3 tools/office-live.py done tom
    python3 tools/office-live.py queue jason "New video: clip.mov"   (waiting for the user's go; the office server does this on a drop)
    python3 tools/office-live.py unqueue jason
    python3 tools/office-live.py clear          (everyone back to the rec room)
    python3 tools/office-live.py show

Entries older than 3 hours drop off by themselves, so a crashed run never leaves someone stuck at a desk.
Standard library only. Never fails a hook: any error is ignored and the call goes on.
"""
import fcntl
import json
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OFFICE = ROOT / "office"
LIVE = OFFICE / "live.json"
LOCK = OFFICE / ".live.lock"
STALE = timedelta(hours=3)
WAIT_STALE = timedelta(hours=24)  # a dropped video waits a day for the user's go, then drops off the view
CHIEF = "chief-of-staff"


def team_ids():
    try:
        html = (OFFICE / "index.html").read_text(encoding="utf-8")
        m = re.search(r'<script id="team" type="application/json">(.*?)</script>', html, re.S)
        return {a["id"] for a in json.loads(m.group(1)).get("agents", []) if a.get("id")}
    except Exception:
        return set()


def now():
    return datetime.now().replace(microsecond=0)


def load():
    try:
        d = json.loads(LIVE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def prune(d):
    agents = d.get("agents") or {}
    cut = now() - STALE
    keep = {}
    for k, v in agents.items():
        try:
            if datetime.fromisoformat(v.get("seen") or v.get("since")) >= cut:
                keep[k] = v
        except Exception:
            pass
    d["agents"] = keep
    wcut = now() - WAIT_STALE
    wait = {}
    for k, v in (d.get("waiting") or {}).items():
        try:
            if datetime.fromisoformat(v.get("since")) >= wcut:
                wait[k] = v
        except Exception:
            pass
    d["waiting"] = wait
    d["runs"] = {k: v for k, v in (d.get("runs") or {}).items() if v in keep}
    return d


def change(fn):
    OFFICE.mkdir(exist_ok=True)
    with open(LOCK, "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        d = prune(load())
        fn(d)
        d["updated"] = now().isoformat()
        tmp = LIVE.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, LIVE)


def short(t, n=60):
    t = " ".join(str(t or "").split())
    return t if len(t) <= n else t[: n - 1] + "…"


def work(aid, task="", run=None):
    def fn(d):
        a = d["agents"].get(aid) or {"since": now().isoformat()}
        if task:
            a["task"] = short(task)
        a.setdefault("task", "")
        a["seen"] = now().isoformat()
        d["agents"][aid] = a
        d["waiting"].pop(aid, None)  # the job started: no longer waiting for the user's go
        if run:
            d.setdefault("runs", {})[run] = aid
    change(fn)


def done(aid=None, run=None):
    def fn(d):
        who = aid or (d.get("runs") or {}).get(run)
        if run:
            (d.get("runs") or {}).pop(run, None)
        if who and who not in (d.get("runs") or {}).values():  # still busy if another run of it is going
            d["agents"].pop(who, None)
    change(fn)


def queue(aid, task=""):
    """Work is waiting for the user's go (a video dropped on the office). Shown as waiting, not working."""
    def fn(d):
        d["waiting"][aid] = {"task": short(task), "since": now().isoformat()}
    change(fn)


def hook():
    try:
        ev = json.load(sys.stdin)
    except Exception:
        return
    name = ev.get("hook_event_name", "")
    ids = team_ids()
    if name == "PreToolUse":
        ti = ev.get("tool_input") or {}
        aid = ti.get("subagent_type") or ""
        if aid in ids and aid != CHIEF:
            work(aid, ti.get("description") or ti.get("prompt", "")[:80])
    elif name == "SubagentStart":
        aid = ev.get("agent_type") or ""
        if aid in ids and aid != CHIEF:
            work(aid, run=ev.get("agent_id"))
    elif name == "SubagentStop":
        aid = ev.get("agent_type") or ""
        run = ev.get("agent_id")
        if (aid in ids and aid != CHIEF) or run:
            done(aid if aid in ids else None, run=run)
    elif name == "UserPromptSubmit":
        if CHIEF in ids:
            work(CHIEF, "Working on your message")
    elif name == "Stop":
        if CHIEF in ids:
            done(CHIEF)


def main():
    args = sys.argv[1:]
    if not args:
        try:
            hook()
        except Exception:
            pass
        return
    cmd = args[0]
    if cmd == "work" and len(args) >= 2:
        work(args[1], " ".join(args[2:]))
    elif cmd == "done" and len(args) >= 2:
        def fn(d):
            d["agents"].pop(args[1], None)
            d["runs"] = {k: v for k, v in (d.get("runs") or {}).items() if v != args[1]}
        change(fn)
    elif cmd == "queue" and len(args) >= 2:
        queue(args[1], " ".join(args[2:]))
    elif cmd == "unqueue" and len(args) >= 2:
        change(lambda d: d["waiting"].pop(args[1], None))
    elif cmd == "clear":
        change(lambda d: d.update(agents={}, runs={}, waiting={}))
    elif cmd != "show":
        print(__doc__)
        return
    print(json.dumps(prune(load()).get("agents", {}), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
