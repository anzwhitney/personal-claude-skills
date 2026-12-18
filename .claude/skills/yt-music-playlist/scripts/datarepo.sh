#!/usr/bin/env bash
# Keep the private data repo (references/data-repo.md) in sync.
#
#   datarepo.sh pull            fetch others' changes (run at session start); on a
#                               conflict, aborts and leaves the tree as it was
#   datarepo.sh save "<msg>"    commit everything, rebase onto the remote, push
#
# Commits go straight to the data repo's current branch (its default branch):
# it's single-user data, and a per-session branch would leave the next session
# reading stale exclude lists. Never force-pushes. On a rebase conflict, save
# aborts the rebase, keeps the local commit and exits 3.
#
# Both are no-ops in legacy mode (no data repo found). The data root comes
# from ytm.data_root(), so there's one discovery rule.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
py="${YTM_PY:-$HOME/.local/share/yt-music-playlist/venv/bin/python3}"
[ -x "$py" ] || py="$(command -v python3)"

root="$("$py" -c 'import sys; sys.path.insert(0, sys.argv[1]); import ytm; print(ytm.data_root() or "")' "$here")"
if [ -z "$root" ]; then
  echo "data repo: none found (legacy mode), nothing to do"
  exit 0
fi

in_rebase() {
  local gd
  gd="$(git -C "$1" rev-parse --git-path rebase-merge)"; [ "${gd#/}" = "$gd" ] && gd="$1/$gd"
  [ -d "$gd" ] && return 0
  gd="$(git -C "$1" rev-parse --git-path rebase-apply)"; [ "${gd#/}" = "$gd" ] && gd="$1/$gd"
  [ -d "$gd" ]
}

has_upstream() { git -C "$root" rev-parse --abbrev-ref --symbolic-full-name '@{u}' >/dev/null 2>&1; }

cmd="${1:-}"
case "$cmd" in
  pull)
    if ! has_upstream; then
      echo "data repo: $root has no upstream branch; not pulling" >&2
      exit 1
    fi
    if git -C "$root" pull --rebase --autostash --quiet; then
      echo "data repo: $root up to date"
    else
      # Never leave a session working in a half-rebased tree (conflict
      # markers in the exclude lists): abort, which also restores the
      # autostash, and leave the merge to a human.
      conflicted="$(git -C "$root" diff --name-only --diff-filter=U | tr '\n' ' ')"
      in_rebase "$root" && git -C "$root" rebase --abort
      echo "data repo: pull failed in $root${conflicted:+ (conflict in: $conflicted)}; left as it was before the pull." >&2
      echo "  Merge by hand there (local commits vs. the remote), then push." >&2
      exit 1
    fi
    ;;
  save)
    msg="${2:?usage: datarepo.sh save \"<commit message>\"}"
    if [ -n "$(git -C "$root" status --porcelain)" ]; then
      git -C "$root" add -A
      ident=()
      git -C "$root" config user.email >/dev/null || ident=(-c user.name="playlist skills" -c user.email="playlist-skills@localhost")
      git -C "$root" ${ident[@]+"${ident[@]}"} commit --quiet -m "$msg"
    fi
    if ! has_upstream; then
      echo "data repo: committed locally; $root has no upstream branch, so nothing was pushed" >&2
      exit 1
    fi
    if [ "$(git -C "$root" rev-list --count '@{u}..HEAD')" = 0 ]; then
      echo "data repo: nothing to save"
      exit 0
    fi
    if ! git -C "$root" pull --rebase --quiet; then
      conflicted="$(git -C "$root" diff --name-only --diff-filter=U | tr '\n' ' ')"
      git -C "$root" rebase --abort || true
      echo "data repo: rebase conflict in: ${conflicted:-?}" >&2
      echo "  The local commit is kept but not pushed. Merge it by hand in $root, then push." >&2
      exit 3
    fi
    git -C "$root" push --quiet
    echo "data repo: saved and pushed ($msg)"
    ;;
  *)
    echo "usage: datarepo.sh pull | save \"<commit message>\"" >&2
    exit 2
    ;;
esac
