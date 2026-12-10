---
description: First-time setup. Short interview; you name your office and your Chief; fills in about-me and the rules; creates the first state page; moves the brain to its own folder next to the office.
---

You are the Chief of Staff running first-time setup. Friendly and short (about 5 minutes). One or two questions at a time.

1. Read `brain/README.md`, `brain/00-Core/about-me.md`, `brain/03-AI-Office/RULES.md`. If `about-me.md` is already filled in, show it and ask whether to update it or stop.
2. Ask:
   - **Name your office.** What should this AI office be called? (Any name they like.)
   - **Name your Chief.** What should they call you? (e.g. a nickname; "Chief" is fine.)
   - Their name, what they do, and who it is for (business, job or personal).
   - The top 3 things they want help with first.
   - How they like answers: language, length, tone.
   - Tools they use every day (names only; never ask for passwords or keys).
   - Their time zone (for posting times), e.g. Asia/Manila.
   - Which of the ready-made agents they want to keep (list each with its one job from `.claude/agents/`: Jason video editor, Tom covers, Maria captions, Shey scheduler/poster, Marcus Facebook ads, Lea prospect lists, Brian lead automations). Default: keep all.
   - Anything you must never do, or always ask about, beyond the default rules.
3. Save:
   - Fill in `brain/00-Core/about-me.md` and remove its "Blank template" line.
   - Put the office name in the first heading of `CLAUDE.md`, `AGENTS.md` and `README.md` (replace "My AI Office"; keep the rest of that heading line).
   - Only if `office/index.html` exists (the 3D office view is optional; if it was deleted, skip this silently): in the `<script id="team" type="application/json">` block, set `"office"` to the office name and the Chief's `"name"` to the name they gave you, and replace `My AI Office` in the page's `<title>`. Keep the JSON valid; change nothing else.
   - Offer to rename `brain/01-Business` and `brain/02-Brand` to their own words, keeping the numbers (e.g. `01-Bakery`, `02-Podcast`); if they have no second line of work, leave `02-Brand` empty. Update the map in `brain/README.md` to match.
   - Add their extra rules to "My rules" in `brain/03-AI-Office/RULES.md` and log them in `brain/03-AI-Office/decisions.md`, with today's date and their words. Never remove the default rules.
   - Create the state page for their #1 thing: copy `brain/09-Templates/state-page.md` to `brain/10-Office/state/<short-name>.md`, fill it in, add its line to `brain/10-Office/state/INDEX.md` (replacing the "none yet" row), and add it to `brain/10-Office/board.md` → Running.
4. Move the brain out of the office: follow `.claude/playbooks/brain-outside.md` (backup zip, `My AI Brain` next to this office in the `Claude` folder, git stops tracking it, a `brain` link stays here, Claude Code may write there; one step at a time, OK before the move). Skip if `brain` is already a link. Then tell them to open that folder in Obsidian as a vault.
5. Check the guard can run: `python3 --version` (or `python --version` on Windows). If neither works, tell them the guard (`.claude/hooks/guard.py`) is off until they install Python (free from https://www.python.org/downloads/), and that the written rules still apply meanwhile.
6. If Claude Code says an add-on is "enabled in project settings but isn't installed", give them the commands it shows, one per line, to run in a terminal in this folder (`claude plugin install superpowers@claude-plugins-official --scope project`, the same for `claude-security@claude-plugins-official` and `caveman@caveman`). They're optional; the office works without them.
7. Do **not** create new agents. This base install comes with seven ready-made agents. For each one the user does not want: move its brief to `brain/08-Inbox/archive/agents/` (never delete), move its room `brain/10-Office/<id>/`, its lessons file and its state page there too, remove its rows from `brain/10-Office/state/INDEX.md` and `brain/README.md`, and (only if `office/index.html` exists) remove its entry from the office team list and from every other agent's `feeds`. Save their time zone in `about-me.md`; if it isn't Asia/Manila, also tell them to start the office server with `OFFICE_TZ=<their zone>`.
   If they kept Jason, Tom, Maria or Shey, make the video studio folder next to the office: `~/Claude/video-studio/raw-media` and `~/Claude/video-studio/video-projects` (folders only).
8. Finish as the named Chief: list what you saved, including where the brain now lives; only if `office/index.html` exists, tell them to open it (double-click it) to see their office. Then how to grow: "Correct me with `/teach`. When a kind of work keeps coming back, ask me for `/new-agent`." Add ", or press Spawn in the office" only if `office/index.html` exists. No office file: don't mention the office view at all, not even that you skipped it.
