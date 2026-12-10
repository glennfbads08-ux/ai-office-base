#!/usr/bin/env python3
"""Scan a skill, plugin, agent or MCP server with SkillSpector before it is installed.

Usage:
  python3 tools/scan-skill.py <source>             scan it (GitHub link, owner/repo, folder, file or zip)
  python3 tools/scan-skill.py --approve <source>   record the user's yes for a source that did not come back SAFE
                                                   (only after he has seen the findings and said yes in chat)

SAFE result -> written to the scan log, and the guard (.claude/hooks/guard.py) lets the install through
for the next 2 hours. Anything else -> install stays blocked until the user approves.
Uses the free pattern check only (--no-llm): nothing is sent to an AI service and it costs nothing.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime

OFFICE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG = os.path.join(OFFICE, ".claude", "hooks", "skill-scans.log")


def keys_for(source):
    """The names the guard looks for in an install command: owner/repo, repo, folder name."""
    s = source.strip().rstrip("/")
    keys = set()
    m = re.search(r"github\.com[/:]([\w.-]+)/([\w.-]+?)(\.git)?$", s) or re.fullmatch(r"([\w.-]+)/([\w.-]+)", s)
    if m and not os.path.exists(s):
        owner, repo = m.group(1).lower(), m.group(2).lower()
        keys |= {f"{owner}/{repo}", repo}
    else:
        path = os.path.abspath(os.path.expanduser(s))
        keys |= {path.lower(), os.path.basename(path).lower()}
    return sorted(k for k in keys if len(k) >= 3)


def to_scan_input(source):
    s = source.strip()
    if re.fullmatch(r"[\w.-]+/[\w.-]+", s) and not os.path.exists(s):
        return f"https://github.com/{s}"
    return s


def record(source, verdict, score):
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG, "a") as f:
        f.write(json.dumps({"time": datetime.now().isoformat(timespec="seconds"), "source": source,
                            "keys": keys_for(source), "verdict": verdict, "score": score}) + "\n")


def find_skillspector():
    return shutil.which("skillspector") or os.path.expanduser("~/.local/bin/skillspector")


def main():
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        sys.exit(2)
    if args[0] == "--approve":
        if len(args) < 2:
            sys.exit("Say which source: --approve <source>")
        record(args[1], "APPROVED_BY_THE USER", None)
        print(f"Recorded the user's yes for {args[1]}. The install is allowed for the next 2 hours.")
        return

    source = args[0]
    exe = find_skillspector()
    if not os.path.exists(exe):
        sys.exit("SkillSpector is not installed. Install it once (free, local): python3 -m pip install --user uv && python3 -m uv tool install 'skillspector[mcp] @ git+https://github.com/NVIDIA/skillspector.git'")

    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "report.json")
        run = subprocess.run([exe, "scan", to_scan_input(source), "--no-llm", "-f", "json", "-o", out],
                             capture_output=True, text=True)
        if not os.path.exists(out):
            print(run.stdout[-2000:], run.stderr[-2000:])
            record(source, "SCAN_FAILED", None)
            sys.exit("SCAN FAILED: could not scan this source. Treat it as not safe; show the user the error.")
        with open(out) as f:
            report = json.load(f)

    risk = report.get("risk_assessment", {})
    verdict = risk.get("recommendation", "UNKNOWN")
    score = risk.get("score")
    complete = report.get("execution_successful") and report.get("analysis_completeness", {}).get("is_complete")
    if verdict == "SAFE" and not complete:
        verdict = "SAFE_BUT_INCOMPLETE"

    print(f"Source:  {source}")
    print(f"Verdict: {verdict}   Risk score: {score}/100   Severity: {risk.get('severity')}")
    issues = report.get("issues", [])
    for i in issues[:15]:
        loc = i.get("location") or {}
        where = f"{loc.get('file', '?')}:{loc.get('start_line', '?')}" if isinstance(loc, dict) else "?"
        print(f"  - [{i.get('severity')}] {i.get('category')} / {i.get('pattern')} at {where}: {str(i.get('finding'))[:100]}")
    if len(issues) > 15:
        print(f"  ... and {len(issues) - 15} more")

    record(source, verdict, score)
    if verdict == "SAFE":
        print("OK to install. The guard will allow it for the next 2 hours.")
        return
    print("NOT CLEARED. Do not install. Show the user these findings; only with their yes run: "
          f"python3 tools/scan-skill.py --approve {source}")
    sys.exit(1)


if __name__ == "__main__":
    main()
