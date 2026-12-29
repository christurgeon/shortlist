#!/usr/bin/env bash
# PreToolUse hook for Edit, Write and NotebookEdit: refuses a file of the main checkout.
# It permits gitignored files (`.env`, `docs/superpowers/`), linked worktrees and unclear cases.
# Exit 2 blocks the call and shows stderr to Claude.
set -u

file=$(python3 -c '
import json, sys
i = json.load(sys.stdin)["tool_input"]
print(i.get("file_path") or i.get("notebook_path") or "")' 2>/dev/null) || exit 0
[ -n "$file" ] || exit 0

dir=$(dirname "$file")
while [ ! -d "$dir" ]; do dir=$(dirname "$dir"); done
cd "$dir" 2>/dev/null || exit 0

# The hook also sees edits to memory files and to other projects.
common=$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || exit 0
ours=$(git -C "${CLAUDE_PROJECT_DIR:-.}" rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || exit 0
[ "$common" = "$ours" ] || exit 0
[ "$(git rev-parse --absolute-git-dir)" = "$common" ] || exit 0
git check-ignore -q "$file" && exit 0

cat >&2 <<'MSG'
Stopped: this file is in the main checkout. Make the change in a worktree:
  scripts/worktree.sh new <type>/<name>   # prints the path
Then edit the same file below that path.
MSG
exit 2
