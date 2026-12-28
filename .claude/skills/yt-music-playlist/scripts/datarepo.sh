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
# The videoId-keyed JSON files merge by key (merge_keyed.py), so two machines
# adding tracks don't conflict. A voice verdict changed on both sides does.
#
# Cloud sessions check each repo out on a claude/... branch with no upstream.
# Both commands first move such a checkout to the default branch.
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

# Move a claude/* checkout with no upstream to the remote's default branch, at
# the same commit, so uncommitted edits carry over and the usual rebase catches
# up. Leaves any other branch alone, and a claude/* branch with its own commits.
use_default_branch() {
  local cur def
  cur="$(git -C "$root" symbolic-ref --quiet --short HEAD)" || return 0
  case "$cur" in claude/*) ;; *) return 0 ;; esac
  has_upstream && return 0
  def="$(git -C "$root" ls-remote --symref origin HEAD 2>/dev/null | sed -n 's|^ref: refs/heads/\(.*\)[[:space:]]HEAD$|\1|p')" || def=""
  if [ -z "$def" ] || ! git -C "$root" fetch --quiet origin "+refs/heads/$def:refs/remotes/origin/$def"; then
    echo "data repo: on $cur, and couldn't fetch the remote's default branch" >&2
    return 0
  fi
  if ! git -C "$root" merge-base --is-ancestor HEAD "origin/$def"; then
    echo "data repo: $cur has commits that aren't on $def; not switching. Merge them into $def by hand." >&2
    return 0
  fi
  if git -C "$root" show-ref --verify --quiet "refs/heads/$def"; then
    git -C "$root" switch --quiet "$def" || return 0
  else
    git -C "$root" switch --quiet --no-track -c "$def" || return 0
  fi
  git -C "$root" config "branch.$def.remote" origin
  git -C "$root" config "branch.$def.merge" "refs/heads/$def"
  # A single-branch clone doesn't track the default branch until told to.
  has_upstream || git -C "$root" remote set-branches --add origin "$def"
  echo "data repo: switched from $cur to $def"
}

# Register the merge drivers in this clone only. Rewritten on every run, since
# the python and script paths can move.
register_merge_drivers() {
  local attrs driver f
  driver="'$py' '$here/merge_keyed.py'"
  git -C "$root" config merge.ytm-cache.driver "$driver --on-conflict ours %O %A %B"
  git -C "$root" config merge.ytm-lyrics.driver "$driver --on-conflict ours --indented %O %A %B"
  git -C "$root" config merge.ytm-verdicts.driver "$driver --on-conflict fail %O %A %B"
  attrs="$(git -C "$root" rev-parse --git-path info/attributes)"
  [ "${attrs#/}" = "$attrs" ] && attrs="$root/$attrs"
  mkdir -p "$(dirname "$attrs")"
  touch "$attrs"
  for f in "audio-features.json merge=ytm-cache" "audio-embeddings.json merge=ytm-cache" \
           "lyrics-cache.json merge=ytm-lyrics" "voice-verdicts.json merge=ytm-verdicts"; do
    grep -qxF "yt-music-playlist/$f" "$attrs" || echo "yt-music-playlist/$f" >>"$attrs"
  done
}

cmd="${1:-}"
case "$cmd" in
  pull)
    use_default_branch
    register_merge_drivers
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
    use_default_branch
    register_merge_drivers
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
