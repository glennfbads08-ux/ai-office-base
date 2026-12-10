#!/bin/zsh
# Uploads changes in the office and the brain to the user's private GitHub repos.
# First time: the Chief makes two private repos with `gh repo create` (after the user's yes) and sets each folder's origin.
# Manual: the Chief runs it when the user says "Backup".
# Does nothing when nothing changed. Never force-pushes. Log: ~/Library/Logs/ai-office-backup.log
# Run it by hand any time: zsh tools/backup-to-github.sh

export PATH="/usr/bin:/bin:/usr/sbin:/sbin:$HOME/.local/bin"
OFFICE="${0:A:h:h}"                 # the office folder (this script lives in its tools/)
BRAIN="${OFFICE}/brain"; BRAIN="${BRAIN:A}"   # the real brain folder the brain link points to
REPOS=("$OFFICE" "$BRAIN")

for dir in "${REPOS[@]}"; do
  name="${dir:t}"
  cd "$dir" 2>/dev/null || { echo "$(date '+%F %T') $name: folder missing, skipped"; continue; }
  git add -A
  if ! git diff --cached --quiet; then
    git commit -q -m "Auto backup $(date '+%Y-%m-%d %H:%M')"
  fi
  # Pick up anything changed on GitHub first, then upload. Stops (no force) if they clash.
  if git pull -q --rebase --autostash origin main && git push -q origin main; then
    echo "$(date '+%F %T') $name: up to date on GitHub"
  else
    git rebase --abort 2>/dev/null
    echo "$(date '+%F %T') $name: UPLOAD FAILED, ask the Chief to check"
  fi
done
