#!/usr/bin/env python3
"""Office guard: turns the most important rules into real checks, so they hold even when a chat forgets them.

Claude Code runs this before every tool call it matches (see .claude/settings.json). It reads the call as JSON and answers:
  - deny: reading or writing .env (keys live there and never leave it).
  - ask:  deleting files, force-pushing or wiping git history, and any connector action that sends, posts, publishes,
          shares, pays or deletes. Claude Code then stops and asks you to approve that one action.
Anything else passes. Standard library only. Change the lists below if your office needs something different.
"""
import json
import re
import sys

SECRET_FILE = re.compile(r"(^|[\\/\s'\"=:])\.env(\.(?!example\b)[\w-]+)?(?=$|[\s'\";|&)<>])")
DELETES = re.compile(r"(^|[;&|(\s])(rm|rmdir|del|erase|rd|unlink|shred|Remove-Item|trash)(\s|$)|git\s+(clean\b|reset\s+--hard|push\s+.*(--force|-f\b))|find\s.*-delete", re.I)
# Connector actions that send or publish but whose names don't say so. Add yours here, e.g. "mcp__myposter__createPost".
EXTRA_OUTWARD_TOOLS = set()
UNTRACK = re.compile(r"git\s+rm\s+(-[\w-]+\s+)*--cached\b(\s+-[\w-]+)*", re.I)
OUTWARD = re.compile(r"(send|reply|forward|post|publish|share|schedul|invite|pay|charge|refund|transfer|delete|trash|remove|archive_|unpublish)", re.I)

# Skill scanning: installs of skills, plugins, marketplaces and MCP servers need a clean SkillSpector scan first
# (tools/scan-skill.py writes .claude/hooks/skill-scans.log; a SAFE or approved entry counts for 2 hours).
import os
from datetime import datetime, timedelta

SCAN_LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "skill-scans.log")
SCAN_VALID = timedelta(hours=2)
SKILL_DIRS = r"(\.claude/(skills|agents|plugins|commands)|\.agents/skills|\.codex/skills)"
INSTALL_CMD = re.compile(
    r"\bclaude\s+(plugins?\s+(install|add|marketplace\s+add)|mcp\s+add)\b"
    r"|\b(npx|bunx|pnpm\s+dlx|yarn\s+dlx)\s+(-\S+\s+)*\S*skill\S*\s+(add|install)\b"
    r"|(^|[;&|(\s])skills?\s+(add|install)\s"
    r"|\b(git\s+clone|curl|wget|unzip|tar|gh\s+repo\s+clone)\b.*" + SKILL_DIRS
    + r"|\b(cp|mv|ln|rsync|ditto)\s[^;&|]*\s\S*" + SKILL_DIRS + r"\S*\s*($|[;&|])", re.I)
# Settings that pull in plugins or MCP servers: "repo": "owner/name", "name@market": true, "url": "..." under mcpServers
NEW_SOURCE = re.compile(r"\"repo\"\s*:\s*\"([\w.-]+/[\w.-]+)\"|\"([\w.-]+@[\w.-]+)\"\s*:\s*true|\"(?:url|command)\"\s*:\s*\"([^\"]+)\"")
SETTINGS_FILE = re.compile(r"(^|[\\/])(settings(\.local)?\.json|\.mcp\.json|\.claude\.json)$")


def cleared_keys():
    keys = set()
    try:
        with open(SCAN_LOG) as f:
            for line in f:
                try:
                    e = json.loads(line)
                except Exception:
                    continue
                if e.get("verdict") in ("SAFE", "APPROVED_BY_THE USER") and \
                        datetime.now() - datetime.fromisoformat(e["time"]) <= SCAN_VALID:
                    keys |= set(e.get("keys", []))
    except FileNotFoundError:
        pass
    return keys


def is_cleared(text):
    text = text.lower()
    return any(k in text for k in cleared_keys())


SCAN_FIRST = ("Rule: every skill, plugin or MCP server is scanned before install. Run "
              "`python3 tools/scan-skill.py <github link, owner/repo or folder>` first. SAFE: retry the install. "
              "Anything else: show the user the findings and wait for their yes.")


def answer(decision, reason):
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": decision, "permissionDecisionReason": reason}}))
    sys.exit(0)


def main():
    try:
        call = json.load(sys.stdin)
    except Exception:
        sys.exit(0)  # not a tool call we understand: let Claude Code handle it
    tool = call.get("tool_name", "") or ""
    args = call.get("tool_input", {}) or {}

    if tool in ("Read", "Edit", "Write", "MultiEdit", "NotebookEdit"):
        path = str(args.get("file_path") or args.get("notebook_path") or "")
        name = re.split(r"[\\/]", path)[-1]
        if name == ".env" or (name.startswith(".env.") and name != ".env.example"):
            answer("deny", "Rule: keys live in .env and are never read or written by the office. Scripts in tools/ load it themselves.")
        if tool != "Read" and SETTINGS_FILE.search(path):
            new = str(args.get("new_string") or args.get("content") or "")
            if tool == "MultiEdit":
                new = " ".join(str(e.get("new_string", "")) for e in args.get("edits", []) or [])
            old = str(args.get("old_string") or "")
            try:
                with open(path) as f:
                    old += f.read()
            except Exception:
                pass
            mcp_block = "mcpServers" in new or path.endswith(".mcp.json")
            for m in NEW_SOURCE.finditer(new):
                if m.group(3) and not mcp_block:
                    continue  # a url/command outside mcpServers (e.g. a hook) is not a plugin source
                src = next(g for g in m.groups() if g)
                if src not in old and not is_cleared(src.split("@")[0]):
                    answer("deny", f"New plugin or MCP source '{src}' in settings. " + SCAN_FIRST)

    if tool == "Bash":
        cmd = str(args.get("command", ""))
        if SECRET_FILE.search(cmd):
            answer("deny", "Rule: keys live in .env and are never read or printed. Scripts in tools/ load it themselves.")
        # "git rm --cached" only stops git tracking a path (e.g. the brain link); the files stay. Real deletes still ask.
        if DELETES.search(UNTRACK.sub("git untrack", cmd)):
            answer("ask", "Rule: never delete. Move it to brain/08-Inbox/archive/ instead, or approve this one deletion.")
        if INSTALL_CMD.search(cmd) and "scan-skill.py" not in cmd and not is_cleared(cmd):
            answer("deny", "This looks like a skill/plugin/MCP install with no clean scan. " + SCAN_FIRST)

    if tool.startswith("mcp__"):
        action = tool.split("__")[-1]
        if tool in EXTRA_OUTWARD_TOOLS or OUTWARD.search(action):
            answer("ask", "Rule: anything sent, public, paid or deleted needs your yes first (brain/10-Office/approvals.md). Approve this one action?")

    sys.exit(0)


if __name__ == "__main__":
    main()
