#!/usr/bin/env bash
# Run worker.py every minute on this Mac (launchd), while you're logged in.
# It does nothing on battery. Needs the venv with audio analysis and a local
# checkout of the private data repo whose remote works without a prompt.
#
#   install_worker.sh               check, install (or update) and start
#   install_worker.sh --uninstall   stop and remove it; keeps the log and clone
set -euo pipefail

label="local.yt-music-playlist.audio-worker"
plist="$HOME/Library/LaunchAgents/$label.plist"
log="$HOME/Library/Logs/yt-music-playlist-worker.log"
domain="gui/$(id -u)"

stop() { launchctl bootout "$domain/$label" 2>/dev/null || true; }

if [ "${1:-}" = --uninstall ]; then
  stop
  rm -f "$plist"
  echo "removed $label"
  exit 0
fi
[ $# -eq 0 ] || { echo "usage: install_worker.sh [--uninstall]" >&2; exit 2; }
[ "$(uname)" = Darwin ] || { echo "launchd is macOS only; elsewhere, run worker.py from cron or a systemd timer" >&2; exit 1; }

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
py="${YTM_PY:-$HOME/.local/share/yt-music-playlist/venv/bin/python3}"

# The job runs this checkout's code from now on, so it has to be a lasting one.
if [ -f "$(git -C "$here" rev-parse --show-toplevel)/.git" ]; then
  echo "refusing: $here is in a git worktree, which may be deleted. Run it from the main checkout." >&2
  exit 1
fi
"$py" -c 'import essentia, yt_dlp, ytmusicapi' 2>/dev/null \
  || { echo "the venv lacks audio analysis; run scripts/cloud/setup.sh first" >&2; exit 1; }
echo "checking access to the data repo ..."
"$py" "$here/worker.py" --status

xml() { printf '%s' "$1" | sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g'; }
mkdir -p "$(dirname "$plist")" "$(dirname "$log")"
cat >"$plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$label</string>
  <key>ProgramArguments</key>
  <array><string>$(xml "$py")</string><string>$(xml "$here/worker.py")</string></array>
  <key>StartInterval</key><integer>60</integer>
  <key>RunAtLoad</key><true/>
  <key>Nice</key><integer>10</integer>
  <key>LowPriorityIO</key><true/>
  <key>StandardOutPath</key><string>$(xml "$log")</string>
  <key>StandardErrorPath</key><string>$(xml "$log")</string>
</dict>
</plist>
EOF
stop
launchctl bootstrap "$domain" "$plist"
echo "installed $label: checks every minute on AC power. Log: $log"
