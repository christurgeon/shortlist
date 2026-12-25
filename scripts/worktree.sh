#!/usr/bin/env bash
# Make and remove a worktree for one change.
#   scripts/worktree.sh new <type>/<name>                  prints the path on the last line
#   scripts/worktree.sh done <type>/<name> [--discard-cache]
# `done` refuses to remove work that is not merged, not committed, or a large saved cache.
set -euo pipefail

MIN_FREE_MB=2048
CACHE_LIMIT_MB=20

die() { echo "worktree: $*" >&2; exit 1; }
usage() { sed -n '2,4s/^# \{0,1\}//p' "$0" >&2; exit 2; }

[ $# -ge 2 ] || usage
command=$1 branch=$2
shift 2

here=$(cd "$(dirname "$0")" && pwd -P)
main=$(dirname "$(cd "$here" && cd "$(git rev-parse --git-common-dir)" && pwd -P)")
cd "$main"
home=${SHORTLIST_WORKTREES:-$(dirname "$main")/worktrees}

imports_from() {    # the source tree that the environment in $1 runs
  (cd "$1" && env -u VIRTUAL_ENV .venv/bin/python -c 'import shortlist; print(shortlist.__file__)')
}

new() {
  [ $# -eq 0 ] || usage
  [ "$branch" != main ] || die "give the change its own branch name"
  local path="$home/${branch//\//-}" free
  [ ! -e "$path" ] || die "$path exists. Use it, or remove it with: done $branch"
  mkdir -p "$home"
  free=$(df -Pm "$home" | awk 'NR==2 {print $4}')
  [ "$free" -ge "$MIN_FREE_MB" ] || die "only $free MB of disk is free; $MIN_FREE_MB MB is necessary"

  git config core.hooksPath .githooks       # relative, so each worktree runs its own copy
  git fetch -q origin main
  git worktree add -q --no-track -b "$branch" "$path" origin/main
  [ ! -f .env ] || ln -s "$main/.env" "$path/.env"
  (cd "$path" && env -u VIRTUAL_ENV uv sync -q --extra edgar --extra bot) >&2

  # `uv sync` can repoint the environment of another checkout without a message.
  case "$(imports_from "$path")" in "$path"/*) ;; *) die "$path runs code from another checkout" ;; esac
  if [ -x .venv/bin/python ]; then
    case "$(imports_from "$main")" in
      "$main"/src/*) ;;
      *) die "the main environment runs code from another checkout. In $main, run: uv sync --extra edgar --extra bot" ;;
    esac
  fi
  echo "$path"
}

merged() {    # the exact local commit is on main, directly or by a squash merge
  local head=$1
  git merge-base --is-ancestor "$head" origin/main && return 0
  gh pr list --head "$branch" --base main --state merged --json headRefOid -q '.[].headRefOid' \
    | grep -qx "$head"
}

finish() {
  local discard=0 path head big
  case "${1:-}" in --discard-cache) discard=1; shift ;; esac
  [ $# -eq 0 ] || usage
  path=$(git worktree list --porcelain | awk -v b="branch refs/heads/$branch" \
    '/^worktree /{p=substr($0, 10)} $0==b{print p}')
  [ -n "$path" ] || die "no worktree has the branch $branch"
  [ "$path" != "$main" ] || die "$branch is in the main checkout"

  [ -z "$(git -C "$path" status --porcelain)" ] || die "$path has changes that are not committed"
  git fetch -q --prune origin
  head=$(git rev-parse "refs/heads/$branch")
  merged "$head" || die "$branch has commits that are not merged into main"
  if [ "$discard" = 0 ] && [ -d "$path/.cache" ]; then
    big=$(du -sm "$path"/.cache/* 2>/dev/null | awk -v m="$CACHE_LIMIT_MB" '$1 > m')
    [ -z "$big" ] || die "large saved data (MB). Move it to $main/.cache, or use --discard-cache:
$big"
  fi

  git worktree remove "$path"
  git branch -q -D "$branch"
  if [ "$(git branch --show-current)" = main ]; then
    git pull -q --ff-only origin main || echo "worktree: main was not updated" >&2
  fi
  echo "removed $path and $branch"
}

case "$command" in
  new) new "$@" ;;
  done) finish "$@" ;;
  *) usage ;;
esac
