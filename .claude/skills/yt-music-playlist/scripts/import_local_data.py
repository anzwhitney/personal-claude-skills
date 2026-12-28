#!/usr/bin/env python3
"""Copy existing local playlist data into the private data repo.

Copies ONLY these files, so nothing else in the state dirs (auth files,
API keys, venvs, models, scratch) can end up in a git repo:

  ~/.local/share/yt-music-playlist/lyrics-cache.json       -> yt-music-playlist/
  ~/.local/share/yt-music-playlist/audio-features.json     -> yt-music-playlist/
  ~/.local/share/yt-music-playlist/audio-embeddings.json   -> yt-music-playlist/
  ~/.local/share/yt-music-playlist/voice-verdicts.json     -> yt-music-playlist/

and, with --from-exclude DIR --data-subdir NAME, one consuming skill's
exclude-playlists.json and exclude-tracks.json from DIR to NAME/.

Writes the .ytm-data-root marker and a README if missing. Refuses to
overwrite a target that differs unless --force. Never runs git: review and
commit the result yourself.

Usage:
    python3 import_local_data.py --to ~/personal-playlist-data --dry-run
    python3 import_local_data.py --to ~/personal-playlist-data
    python3 import_local_data.py --to ~/personal-playlist-data \\
        --from-exclude ~/.local/share/my-skill --data-subdir my-skill
"""
from __future__ import annotations

import argparse
import filecmp
import shutil
import sys
from pathlib import Path

DEFAULT_STATE = Path.home() / ".local" / "share" / "yt-music-playlist"
EXCLUDE_FILES = ("exclude-playlists.json", "exclude-tracks.json")
STATE_FILES = ("lyrics-cache.json", "audio-features.json", "audio-embeddings.json", "voice-verdicts.json")
MARKER = ".ytm-data-root"  # ytm.DATA_ROOT_MARKER; kept literal so this runs without the venv
README = """# personal-playlist-data

Private data for the playlist skills in
[personal-claude-skills](https://github.com/anzwhitney/personal-claude-skills):
exclude lists, plan files, voice verdicts and audio-analysis caches. The skills
find this repo next to their checkout (or via `YTM_DATA_ROOT`) and commit to it
directly with `datarepo.sh save`. Keep it private.

- `yt-music-playlist/`: lyrics, audio-feature, embedding and voice-verdict caches;
  `plans/` for generic playlists.
- One directory per skill that builds on it: `exclude-playlists.json`,
  `exclude-tracks.json`, `candidate-playlists.json`; `plans/` for its plans.
"""


def copies(to: Path, from_state: Path, from_exclude: Path | None, data_subdir: str | None) -> list[tuple[Path, Path]]:
    pairs = [(from_exclude / f, to / data_subdir / f) for f in EXCLUDE_FILES] if from_exclude and data_subdir else []
    pairs += [(from_state / f, to / "yt-music-playlist" / f) for f in STATE_FILES]
    return pairs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--to", required=True, metavar="DATA_ROOT", help="the data repo's checkout")
    parser.add_argument("--from-state", type=Path, default=DEFAULT_STATE, help=f"default {DEFAULT_STATE}")
    parser.add_argument("--from-exclude", type=Path, metavar="DIR", help="a consuming skill's old exclude_dir")
    parser.add_argument("--data-subdir", metavar="NAME", help="that skill's data_subdir, where its lists go")
    parser.add_argument("--dry-run", action="store_true", help="say what would be copied; write nothing")
    parser.add_argument("--force", action="store_true", help="overwrite targets that differ from the source")
    args = parser.parse_args(argv)
    if bool(args.from_exclude) != bool(args.data_subdir):
        parser.error("--from-exclude and --data-subdir go together")
    to = Path(args.to).expanduser()
    if not to.is_dir():
        parser.error(f"{to} isn't a directory (clone the data repo first)")

    plan, refused = [], []
    from_exclude = args.from_exclude.expanduser() if args.from_exclude else None
    for src, dest in copies(to, args.from_state.expanduser(), from_exclude, args.data_subdir):
        if not src.is_file():
            print(f"skip (no source): {src}")
        elif dest.exists() and filecmp.cmp(src, dest, shallow=False):
            print(f"same: {dest}")
        elif dest.exists() and not args.force:
            refused.append(dest)
            print(f"REFUSED (differs; --force to overwrite): {dest}")
        else:
            plan.append((src, dest))
            print(f"{'would copy' if args.dry_run else 'copy'}: {src} -> {dest} ({src.stat().st_size:,} bytes)")
    extras = [(to / MARKER, ""), (to / "README.md", README)]
    for path, text in extras:
        if not path.exists():
            print(f"{'would write' if args.dry_run else 'write'}: {path}")

    if not args.dry_run:
        for src, dest in plan:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
        for path, text in extras:
            if not path.exists():
                path.write_text(text)
    verb = "would copy" if args.dry_run else "copied"
    print(f"\n{len(plan)} file(s) {verb}, {len(refused)} refused. Nothing was committed: review with "
          f"`git -C {to} status`, then commit and push.")
    return 1 if refused else 0


if __name__ == "__main__":
    sys.exit(main())
