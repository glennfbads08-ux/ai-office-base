# My AI Office

_A ready-made AI workforce for Claude Code: a **Chief of Staff**, seven specialist agents, a numbered brain you read in Obsidian, posting and lead automations, and a 3D office with a live Automation panel. You name the office and the Chief during `/setup` and keep only the agents you want._

Built on [O2San Base Install](https://github.com/elronnaranja/O2San-Base-Install) by Elron Naranja (the Chief of Staff, the brain, the guard, the commands and the 3D office). This version adds a full team, posting scripts, a post timer, the Automation panel and a skill scanner, as used in a real one-person business.

## Install
1. Make a `Claude` folder in your **home folder** (not the Desktop, Documents, iCloud Drive, OneDrive or Dropbox), and an empty office folder inside it, e.g. `Claude/My AI Office`.
2. Open that folder in Claude Code (desktop app: Code tab → choose folder) and say yes to trust it.
3. Paste:
```
Install my AI office in this folder from https://github.com/glennfbads08-ux/ai-office-base (copy every file into this folder, not a subfolder), then run /setup.
```
**With a terminal instead:** `git clone https://github.com/glennfbads08-ux/ai-office-base "My AI Office"`, open the folder in Claude Code and type `/setup`.

`/setup` takes about 5 minutes: you name your office and your Chief, pick which agents to keep, and the Chief saves who you are and your rules. It also moves the brain (your notes) out of the office into its own `My AI Brain` folder next to it and leaves a link behind. Open `My AI Brain` in Obsidian ("Open folder as vault").

## What you need
| Tool | Why |
|---|---|
| Claude desktop app (Pro or Max) | Runs the Chief and the agents |
| Python 3 from python.org (includes Python Launcher) | Runs the guard and every script. Check: `python3 --version` |
| Obsidian | Read and edit the brain |
| Git, a GitHub account and `gh` | Private backups (`gh auth login` once) |
| Chrome + the Claude in Chrome extension | For sites with no API (TikTok Studio, Ads Manager) |
| ffmpeg (`brew install ffmpeg`) | Only if you keep the video crew |

## The team
| Agent | One job | Starts when |
|---|---|---|
| Chief of Staff | Plans, delegates, checks, keeps the board and approvals | Every request |
| Jason | Edits raw footage into final videos (ffmpeg + transcript) | You give a video |
| Tom | 9:16 covers from Jason's final | Jason finishes (automatic) |
| Maria | Captions, hashtags, YouTube text | Jason finishes (automatic) |
| Shey | Posting times, packages, posts after your yes | Captions + cover ready |
| Marcus | Facebook ad campaigns as paused drafts, reports | Only when you ask |
| Lea | Prospect lists with public contact details, no outreach | You ask for leads |
| Brian | Lead reminders and the leads Google Sheet | You ask for follow-ups |

Don't need some of them? `/setup` archives the ones you skip. Need a new one later? `/new-agent`.

## Connect your tools
- **Google (Gmail, Calendar, Sheets, Drive, Docs):** Claude app → Settings → Connectors. Then ask the Chief to give Brian the Sheets, Calendar and Gmail-draft tools (connector tool names differ per account).
- **Facebook + Instagram, YouTube, TikTok, LinkedIn:** each `tools/post-*.py` script has `auth` (sign in once; it saves the token itself), `check` and `post --approval A-00X`. Keys go in `.env` (copy `.env.example`). TikTok also needs `tools/tiktok-callback/callback.html` hosted on an https page (e.g. GitHub Pages).
- **Scheduled posts with Claude closed:** `python3 tools/post-timer.py install` (a macOS background job that runs approved posts at their time).

## See your office
- Quick look: double-click `office/index.html`.
- Live, with the Automation panel: `python3 tools/office-status.py --serve --port 8767`, then open `http://localhost:8767` and `http://localhost:8767/flow.html`. Not in the Philippines? Start it with `OFFICE_TZ=<your zone>` in front.
- Drop a video on the office: it lands in `~/Claude/video-studio/raw-media/` and the video crew waits for your go.

## Grow it
- **`/teach <what to change>`**: save a correction so it sticks. For an agent: `/teach maria: shorter hooks`.
- **`/new-agent`** (or the Spawn button): one new agent when one kind of work keeps coming back.
- **`/tidy`**: every few weeks, merge duplicate rules.
- **"Backup"**: uploads the office and the brain to your two private GitHub repos (`tools/backup-to-github.sh`).
- **One task, one chat.** The brain remembers; long chats don't.

## Safety defaults
Asks before anything sent, public or paid (every one goes in `brain/10-Office/approvals.md`, and the posting scripts refuse to run unless the approval says Approved). No passwords or keys in files (use `.env`, never committed). Never deletes; archives instead. Plain language.

The guard (`.claude/hooks/guard.py`, run by Claude Code before every action) blocks reading `.env`, asks before any deletion or anything sent, posted, paid or deleted through a connector, and blocks installing outside skills, plugins or MCP servers until `python3 tools/scan-skill.py <source>` says SAFE (the scan uses NVIDIA's free SkillSpector; `scan-skill.py` prints the one-time install command if it's missing).

## What's inside
```
CLAUDE.md / AGENTS.md      Chief of Staff instructions (Claude Code / Codex and others)
.claude/agents/            the Chief + 7 agents, each with only the tools its job needs
.claude/commands/          /setup, /teach, /new-agent, /office, /tidy
.claude/hooks/guard.py     the guard
.claude/settings.json      turns on the guard and the live-office hooks
.claude/playbooks/         quick commands ("Status", "What needs me?", "Go Shey", "Stop all") + brain-outside.md
tools/                     posting scripts, post timer, office server, skill scanner, backup
office/                    3D office (index.html) + Automation panel (flow.html)
brain/                     blank brain; /setup moves it out to My AI Brain
```

## Add-ons
Claude Code offers these when you open the folder. Optional: `superpowers` (planning habits), `claude-security` (code scanning), `caveman` (short replies, off by default). If one says "enabled but isn't installed", run the command it shows.
