#!/usr/bin/env bash
# Provision the yt-music-playlist venv, its requirements and the audio models.
# Idempotent: a second run only re-checks. Used by a cloud environment's setup
# script and by preflight.sh; fine to run locally too.
#
#   YTM_VENV=DIR           venv location (default ~/.local/share/yt-music-playlist/venv)
#   YTM_SETUP_NO_AUDIO=1   skip requirements-audio.txt and the models
set -euo pipefail

skill="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
venv="${YTM_VENV:-$HOME/.local/share/yt-music-playlist/venv}"
py="$venv/bin/python3"

# essentia-tensorflow has wheels for CPython 3.10-3.13 only.
supported() { "$1" -c 'import sys; sys.exit(not ((3, 10) <= sys.version_info[:2] <= (3, 13)))' 2>/dev/null; }

if [ -x "$py" ] && supported "$py"; then
  echo "venv: ok ($("$py" -V 2>&1), $venv)"
else
  if [ -e "$venv" ]; then
    # Only ever delete a venv: YTM_VENV is user-supplied, and a typo must not cost a directory.
    if [ ! -f "$venv/pyvenv.cfg" ]; then
      echo "venv: $venv exists but isn't a venv (no pyvenv.cfg); refusing to replace it. Fix YTM_VENV." >&2
      exit 1
    fi
    echo "venv: $venv has no usable python (3.10-3.13); rebuilding"
    rm -rf "$venv"
  fi
  mkdir -p "$(dirname "$venv")"
  if command -v uv >/dev/null; then
    uv python install 3.13
    uv venv --quiet --python 3.13 "$venv"
  else
    base=""
    for cand in python3.13 python3.12 python3.11 python3.10 python3; do
      if command -v "$cand" >/dev/null && supported "$(command -v "$cand")"; then base="$(command -v "$cand")"; break; fi
    done
    [ -n "$base" ] || { echo "venv: no uv and no python 3.10-3.13 found; install one" >&2; exit 1; }
    "$base" -m venv "$venv"
  fi
  echo "venv: created ($("$py" -V 2>&1), $venv)"
fi

install() {
  if command -v uv >/dev/null; then
    uv pip install --quiet --python "$py" -r "$1"
  else
    "$py" -m pip install --quiet --disable-pip-version-check -r "$1"
  fi
}

install "$skill/requirements.txt"
echo "requirements.txt: installed"

if [ "${YTM_SETUP_NO_AUDIO:-}" = 1 ]; then
  echo "audio: skipped (YTM_SETUP_NO_AUDIO=1)"
else
  if "$py" -c 'import essentia' 2>/dev/null; then
    echo "requirements-audio.txt: already installed"
  else
    install "$skill/requirements-audio.txt"
    echo "requirements-audio.txt: installed"
  fi
  PYTHONPATH="$skill/scripts" "$py" -c 'import audio; audio.ensure_models()'
  echo "audio models: ok"
fi
