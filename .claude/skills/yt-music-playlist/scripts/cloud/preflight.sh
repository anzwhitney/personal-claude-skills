#!/usr/bin/env bash
# Make this session ready for the playlist skills and report what's missing.
# Run first in every session, local or cloud (SKILL.md "Preflight"). It:
#   - builds the venv with setup.sh if it or a requirement is missing;
#   - finds the private data repo and pulls it; in a cloud session without
#     one, tries to clone it next to the skills repo (with $YTM_DATA_REPO_TOKEN
#     if set, which is never written to disk);
#   - prints one status line per item, never a secret's value.
# Exits non-zero only if the venv can't be built.
set -uo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
scripts="$(cd "$here/.." && pwd)"
venv="${YTM_VENV:-$HOME/.local/share/yt-music-playlist/venv}"
py="${YTM_PY:-$venv/bin/python3}"
cloud=false
[ "${CLAUDE_CODE_REMOTE:-}" = true ] && cloud=true

ytm_py() { PYTHONPATH="$scripts" "$py" -c "$1" 2>&1; }

# --- venv ---------------------------------------------------------------
if ! "$py" -c 'import ytmusicapi, google.auth, requests' >/dev/null 2>&1; then
  echo "preflight: venv or requirements missing; running setup.sh (can take minutes) ..."
  if ! YTM_VENV="$venv" bash "$here/setup.sh"; then
    echo "venv MISSING (setup.sh failed; see above)"
    exit 1
  fi
  py="$venv/bin/python3"
fi
status=("venv OK ($("$py" -V 2>&1))")
if "$py" -c 'import essentia' >/dev/null 2>&1; then
  status+=("audio OK")
else
  status+=("audio OFF (uncached tracks won't be analyzed; run setup.sh without YTM_SETUP_NO_AUDIO)")
fi

# --- data repo ----------------------------------------------------------
data_root() { ytm_py 'import ytm; print(ytm.data_root() or "")'; }
root="$(data_root)" || { status+=("data root ERROR: $root"); root="!"; }

if [ -z "$root" ] && $cloud; then
  name="${YTM_DATA_REPO_NAME:-personal-playlist-data}"
  owner="${YTM_DATA_REPO_OWNER:-anzwhitney}"
  skills_repo="$(git -C "$scripts" rev-parse --show-toplevel 2>/dev/null)"
  dest="$(dirname "${skills_repo:-$HOME/x}")/$name"
  url="https://github.com/$owner/$name.git"
  # Reads the token from the environment at call time, so nothing secret lands
  # in .git/config; the helper also serves datarepo.sh's later pushes.
  helper='!f() { test -n "$YTM_DATA_REPO_TOKEN" && echo username=x-access-token && echo "password=$YTM_DATA_REPO_TOKEN"; }; f'
  if [ ! -e "$dest" ]; then
    echo "preflight: no data repo in this session; trying to clone $owner/$name ..."
    if [ -n "${YTM_DATA_REPO_TOKEN:-}" ]; then
      GIT_TERMINAL_PROMPT=0 git -c credential.helper= -c credential.helper="$helper" clone --quiet "$url" "$dest" \
        && git -C "$dest" config credential.helper "$helper"
    else
      GIT_TERMINAL_PROMPT=0 git clone --quiet "$url" "$dest"
    fi || echo "preflight: couldn't clone $owner/$name (see references/cloud.md, \"data root MISSING\")"
    root="$(data_root)" || root="!"
  fi
fi

case "$root" in
  "!") ;;
  "")
    if $cloud; then
      status+=("data root MISSING-IN-CLOUD (curate and dry-run only; no create/sync/finalize; see references/cloud.md)")
    else
      status+=("data root LEGACY (no personal-playlist-data checkout; using ~/.local/share paths)")
    fi
    ;;
  *)
    if pulled="$(YTM_PY="$py" bash "$scripts/datarepo.sh" pull 2>&1)"; then
      printf '%s\n' "$pulled" | grep '^data repo: switched' || true
      status+=("data root $root (pulled)")
    else
      status+=("data root $root (PULL FAILED: $pulled)")
    fi
    ;;
esac

# --- write credentials ----------------------------------------------------
writer="${YTM_WRITER:-dataapi}"
creds="$(ytm_py '
import os, youtube_api
try:
    youtube_api.load_credentials_info()
    print("ok")
except youtube_api.CredentialsError as exc:
    present = os.environ.get(youtube_api.CREDENTIALS_ENV) or youtube_api.credentials_file().exists()
    print(("invalid: " + str(exc)) if present else "missing")
')"
if [ -n "${YTM_GOOGLE_OAUTH_JSON:-}" ] || $cloud; then label="YTM_GOOGLE_OAUTH_JSON"; else label="google-oauth.json"; fi
case "$creds" in
  ok) status+=("$label set") ;;
  missing) if $cloud; then doc=references/cloud.md; else doc='references/ytmusicapi-guide.md, "Google OAuth for playlist writes"'; fi
           status+=("$label MISSING (playlist writes need it; see $doc)") ;;
  *) status+=("$label INVALID (${creds#invalid: })") ;;
esac
status+=("writer $writer")

# --- network (cloud only) -------------------------------------------------
probe() {
  local err code
  err="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 15 "$1" 2>&1)"
  code=$?
  if [ $code -eq 0 ]; then
    echo "$2 reachable (HTTP $err)"
  elif printf '%s' "$err" | grep -q "CONNECT.*403"; then
    echo "$2 BLOCKED (CONNECT 403: add it to the environment's allowed domains; see references/cloud.md)"
  else
    echo "$2 UNREACHABLE (${err##*) })"
  fi
}
if $cloud; then
  status+=("$(probe https://music.youtube.com/ music.youtube.com)")
  status+=("$(probe https://www.googleapis.com/discovery/v1/apis www.googleapis.com)")
fi

for line in "${status[@]}"; do echo "$line"; done
exit 0
