"""Shared helpers for the yt-music-playlist skill.

Holds the shared runtime-state paths (auth file, lyrics cache), and small
wrappers around ytmusicapi used by the other scripts. Nothing in here is a
CLI entrypoint on its own.

Auth and the lyrics cache are account-level, not specific to any one
playlist protocol, so they live in a shared state dir used by every
consumer of this skill. Exclude lists (which playlists/tracks not to
reuse) are protocol-specific, so callers pass in their own `exclude_dir`
rather than this module hard-coding one.
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from typing import Any

STATE_DIR = Path.home() / ".local" / "share" / "yt-music-playlist"
AUTH_FILE = STATE_DIR / "browser.json"
LYRICS_CACHE_FILE = STATE_DIR / "lyrics-cache.json"


def ensure_state_dir() -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)


def get_client():
    """Return an authenticated YTMusic client, or raise a clear error."""
    from ytmusicapi import YTMusic

    if not AUTH_FILE.exists():
        raise FileNotFoundError(
            f"No auth file at {AUTH_FILE}. Run scripts/setup_auth.py first."
        )
    return YTMusic(str(AUTH_FILE))



# --- Command lines that take videoIds ---
# A videoId can start with "-" (e.g. -X4JPBx0Ez0), which argparse reads as an
# unknown option. parse_args_with_video_ids() shields such tokens so they
# work anywhere a track is expected: positionally, after an nargs option, or
# as an option's value.
_DASH_VIDEO_ID_RE = re.compile(r"^-[A-Za-z0-9_-]{10}$")
_SHIELD = "\x00"


def parse_args_with_video_ids(parser, argv: list[str] | None = None):
    """parser.parse_args(argv), accepting "-"-leading videoIds as values."""
    import sys

    argv = list(sys.argv[1:] if argv is None else argv)
    options = parser._option_string_actions
    shielded = []
    for i, arg in enumerate(argv):
        if arg == "--":
            shielded += argv[i:]
            break
        if (_DASH_VIDEO_ID_RE.match(arg) and arg not in options
                and arg[:2] not in options):  # not a short option with attached value
            arg = _SHIELD + arg
        shielded.append(arg)
    args = parser.parse_args(shielded)

    def unshield(value):
        if isinstance(value, str) and value.startswith(_SHIELD):
            return value[len(_SHIELD):]
        if isinstance(value, list):
            return [unshield(v) for v in value]
        return value

    for name, value in vars(args).items():
        setattr(args, name, unshield(value))
    return args

# --- Track identity across videoIds ---
# The same recording can appear under several videoIds (an album track and
# its single, a re-upload), so "already used" can't rely on videoId alone.
# track_key() names a recording by its first artist, base title and version
# tags; lengths that differ by more than SAME_LENGTH_TOLERANCE_S mark a
# different cut of the same name (an unlabeled edit or live take).
SAME_LENGTH_TOLERANCE_S = 5
_QUALIFIER_RE = re.compile(r"\(([^()]*)\)|\[([^\[\]]*)\]")
_FEAT_RE = re.compile(r"\s(?:feat\.?|ft\.?|featuring)\s.*$", re.IGNORECASE)
# Qualifiers that label a release, not a different recording.
_IGNORED_QUALIFIER_RE = re.compile(
    r"^(?:(?:\d{4} )?(?:digital(?:ly)? )?remaster(?:ed)?(?: \d{4})?(?: version)?"
    r"|album version|original mix|official (?:music )?(?:audio|video)|audio)$")


def _fold(text: str) -> str:
    """Lowercase, strip accents and punctuation, collapse whitespace."""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = text.casefold().replace("&", " and ")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def track_key(artist: str, title: str) -> str:
    """Identity of a recording: "artist|base title|version tags".

    Bracketed qualifiers, a trailing " - qualifier" and a "feat. X" clause
    become version tags, so "Origins (Extended)" and "Repetition (feat. James
    Yorkston)" stay distinct from "Origins" and "Repetition", while
    "Flown - Remastered 2021" matches "Flown". Only the first artist counts,
    because YouTube Music lists guest artists inconsistently between releases.
    """
    tags = []
    for m in _QUALIFIER_RE.finditer(title):
        tags.append(m.group(1) if m.group(1) is not None else m.group(2))
    base = _QUALIFIER_RE.sub(" ", title)
    base, dash, suffix = base.partition(" - ")
    if dash:
        tags.append(suffix)
    feat = _FEAT_RE.search(base)
    if feat:
        tags.append(feat.group(0))
        base = base[:feat.start()]
    folded = sorted({t for t in map(_fold, tags) if t and not _IGNORED_QUALIFIER_RE.match(t)})
    first_artist = re.split(r",| & ", artist, maxsplit=1)[0]
    return f"{_fold(first_artist)}|{_fold(base)}|{','.join(folded)}"


def label_key(label: str) -> str:
    """track_key() of an "Artist - Title" label (split at the first " - ")."""
    artist, _, title = label.partition(" - ")
    return track_key(artist, title)


def same_length(a: int | None, b: int | None) -> bool:
    """True if two durations match, or either is unknown."""
    return a is None or b is None or abs(a - b) <= SAME_LENGTH_TOLERANCE_S


class UsedTracks:
    """Tracks that must not be reused, matched by videoId or by recording.

    match() returns ("same", entry) for the same videoId, or the same
    track_key() at the same length; ("version", entry) for the same key at a
    different length, which is worth a listen but may be a different cut;
    or None. Entries added with any_version=True (banned tracks) also give
    ("version", entry) for any other version of the title: a remix or edit
    can be substantially different, so it's for the user to judge.
    """

    def __init__(self) -> None:
        self.by_id: dict[str, dict[str, Any]] = {}
        self.by_key: dict[str, list[dict[str, Any]]] = {}
        self.by_base: dict[str, list[dict[str, Any]]] = {}

    def add(self, video_id: str | None, artist: str, title: str,
            duration_seconds: int | None = None, source: str | None = None,
            any_version: bool = False) -> None:
        entry = {"videoId": video_id, "label": f"{artist} - {title}",
                 "duration_seconds": duration_seconds, "source": source}
        if video_id:
            self.by_id.setdefault(video_id, entry)
        key = track_key(artist, title)
        self.by_key.setdefault(key, []).append(entry)
        if any_version:
            self.by_base.setdefault(_base_key(key), []).append(entry)

    def add_track(self, track: dict[str, Any], source: str | None = None) -> None:
        """Add a ytmusicapi playlist track, or a resolve_track() result."""
        if "artist" in track:
            artist = track["artist"]
        else:
            artists = track.get("artists") or []
            artist = artists[0]["name"] if artists else "Unknown"
        self.add(track.get("videoId"), artist, track.get("title") or "",
                 track.get("duration_seconds"), source)

    def without(self, video_ids: set[str]) -> "UsedTracks":
        """A copy minus every entry with one of these videoIds (for --sync,
        where a playlist's own tracks aren't "used" by itself)."""
        copy = UsedTracks()
        for mine, theirs in ((self.by_key, copy.by_key), (self.by_base, copy.by_base)):
            for key, entries in mine.items():
                kept = [e for e in entries if e["videoId"] not in video_ids]
                if kept:
                    theirs[key] = kept
        copy.by_id = {v: e for v, e in self.by_id.items() if v not in video_ids}
        return copy

    def match(self, video_id: str | None, artist: str, title: str,
              duration_seconds: int | None = None) -> tuple[str, dict[str, Any]] | None:
        if video_id and video_id in self.by_id:
            return "same", self.by_id[video_id]
        key = track_key(artist, title)
        entries = self.by_key.get(key, [])
        for entry in entries:
            if same_length(entry["duration_seconds"], duration_seconds):
                return "same", entry
        entries = entries or self.by_base.get(_base_key(key), [])
        return ("version", entries[0]) if entries else None


def _base_key(key: str) -> str:
    """A track_key() without its version tags."""
    return key.rpartition("|")[0]


# --- Exclude lists (per-consumer, directory passed in by caller) ---
# Two sibling files per exclude_dir: exclude-playlists.json (whole playlists
# whose tracks should never be reused) and exclude-tracks.json (individual
# tracks permanently banned regardless of playlist), deliberately keyed by
# "id" vs "videoId" so the two files' schemas stay visually distinguishable.

def _exclude_playlists_file(exclude_dir: Path | str) -> Path:
    return Path(exclude_dir) / "exclude-playlists.json"


def _exclude_tracks_file(exclude_dir: Path | str) -> Path:
    return Path(exclude_dir) / "exclude-tracks.json"


def load_exclude_list(exclude_dir: Path | str) -> list[dict[str, str]]:
    f = _exclude_playlists_file(exclude_dir)
    if not f.exists():
        return []
    return json.loads(f.read_text())


def save_exclude_list(exclude_dir: Path | str, entries: list[dict[str, str]]) -> None:
    Path(exclude_dir).mkdir(parents=True, exist_ok=True)
    _exclude_playlists_file(exclude_dir).write_text(json.dumps(entries, indent=2, ensure_ascii=False) + "\n")


def add_to_exclude_list(exclude_dir: Path | str, playlist_id: str, name: str) -> list[dict[str, str]]:
    entries = load_exclude_list(exclude_dir)
    if not any(e["id"] == playlist_id for e in entries):
        entries.append({"id": playlist_id, "name": name})
        save_exclude_list(exclude_dir, entries)
    return entries


def remove_from_exclude_list(exclude_dir: Path | str, playlist_ids: list[str]) -> list[dict[str, str]]:
    ids = set(playlist_ids)
    entries = [e for e in load_exclude_list(exclude_dir) if e["id"] not in ids]
    save_exclude_list(exclude_dir, entries)
    return entries


def get_excluded_playlist_tracks(client, exclude_dir: Path | str) -> UsedTracks:
    """Every track in the exclude-list's playlists, fetched live."""
    used = UsedTracks()
    for entry in load_exclude_list(exclude_dir):
        try:
            playlist = client.get_playlist(entry["id"], limit=None)
        except Exception as exc:  # noqa: BLE001 - surface but don't abort the run
            print(f"  warning: could not fetch excluded playlist {entry['id']!r} "
                  f"({entry.get('name', '?')}): {exc}")
            continue
        for track in playlist.get("tracks", []):
            used.add_track(track, source=entry.get("name") or entry["id"])
    return used


# --- Permanent per-track exclusion list (tracks banned regardless of playlist) ---

def load_exclude_tracks(exclude_dir: Path | str) -> list[dict[str, Any]]:
    f = _exclude_tracks_file(exclude_dir)
    if not f.exists():
        return []
    return json.loads(f.read_text())


def save_exclude_tracks(exclude_dir: Path | str, entries: list[dict[str, Any]]) -> None:
    Path(exclude_dir).mkdir(parents=True, exist_ok=True)
    _exclude_tracks_file(exclude_dir).write_text(json.dumps(entries, indent=2, ensure_ascii=False) + "\n")


def add_to_exclude_tracks(exclude_dir: Path | str, video_id: str, name: str,
                          duration_seconds: int | None = None) -> list[dict[str, Any]]:
    entries = load_exclude_tracks(exclude_dir)
    if not any(e["videoId"] == video_id for e in entries):
        entry: dict[str, Any] = {"videoId": video_id, "name": name}
        if duration_seconds:
            entry["duration_seconds"] = duration_seconds
        entries.append(entry)
        save_exclude_tracks(exclude_dir, entries)
    return entries


def get_used_tracks(client, exclude_dir: Path | str) -> UsedTracks:
    """Union of (a) tracks in every excluded playlist and (b) the permanent
    per-track exclude list, matched by videoId or by recording (see
    UsedTracks). This is what playlist-building should check against.
    Exclude-track entries without a stored length match any length, and any
    other version of a banned title is an advisory match."""
    used = get_excluded_playlist_tracks(client, exclude_dir)
    for e in load_exclude_tracks(exclude_dir):
        artist, _, title = e.get("name", "").partition(" - ")
        used.add(e.get("videoId"), artist, title, e.get("duration_seconds"), "track exclude-list",
                 any_version=True)
    return used


# --- Instrumental/vocal detection (optional, policy-gated by the caller) ---
# Detection combines a hard lyrics-text signal (check_vocals) with a soft
# title heuristic (is_likely_vocal_title). Whether/how these are enforced
# (block vs flag vs off, and any exception for a closing vocal track) is a
# protocol policy decision made by build_playlist.py, not by this module.
VOCAL_TITLE_MARKERS = ("feat.", "ft.", "featuring", "(feat", "(ft")


def load_lyrics_cache() -> dict[str, bool]:
    if not LYRICS_CACHE_FILE.exists():
        return {}
    return json.loads(LYRICS_CACHE_FILE.read_text())


def save_lyrics_cache(cache: dict[str, bool]) -> None:
    ensure_state_dir()
    LYRICS_CACHE_FILE.write_text(json.dumps(cache, indent=2, ensure_ascii=False) + "\n")


def check_vocals(client, video_id: str) -> bool | None:
    """True = confirmed lyrics text found, False = confirmed none available,
    None = lookup failed/inconclusive. Only True/False are cached -- a failed
    lookup is retried on the next run rather than silently treated as safe."""
    cache = load_lyrics_cache()
    if video_id in cache:
        return cache[video_id]
    try:
        watch = client.get_watch_playlist(videoId=video_id)
        browse_id = (watch or {}).get("lyrics")
        if not browse_id:
            result = False
        else:
            lyrics = client.get_lyrics(browse_id)
            text = (lyrics or {}).get("lyrics")
            result = bool(text and text.strip())
    except Exception:  # noqa: BLE001 - inconclusive, not a confirmed non-match
        return None
    cache[video_id] = result
    save_lyrics_cache(cache)
    return result


def is_likely_vocal_title(track: dict[str, Any]) -> bool:
    """Cheap title-based heuristic, OR'd alongside check_vocals()."""
    title = (track.get("title") or "").lower()
    if any(marker in title for marker in VOCAL_TITLE_MARKERS):
        return True
    # Tracks only catalogued as a "video" (not a "song") skew more often
    # toward non-instrumental content on YouTube Music -- weak signal.
    return track.get("matched_filter") == "videos"


def resolve_candidates(client, query: str, limit: int = 5) -> list[dict[str, Any]]:
    """Resolve a free-text 'Artist - Title' query to up to `limit` candidate
    tracks, for disambiguating between versions/edits/covers before
    committing a query to a plan (search results are fuzzy and the top hit
    isn't always the intended one -- see search_tracks.py -n).

    Tries the "songs" filter first, falls back to "videos" only if that comes
    up completely empty (some tracks are only catalogued as videos on
    YouTube Music). De-duplicates by videoId.
    """
    candidates: list[dict[str, Any]] = []
    seen: set[str] = set()
    for filt in ("songs", "videos"):
        try:
            results = client.search(query, filter=filt, limit=limit)
        except Exception:  # noqa: BLE001
            results = []
        for r in results:
            vid = r.get("videoId")
            if not vid or vid in seen:
                continue
            seen.add(vid)
            artists = r.get("artists") or []
            candidates.append({
                "query": query,
                "videoId": vid,
                "title": r.get("title"),
                "artist": artists[0]["name"] if artists else "Unknown",
                "duration_seconds": r.get("duration_seconds"),
                "matched_filter": filt,
            })
        if candidates:
            break
    return candidates[:limit]


def resolve_track(client, query: str) -> dict[str, Any] | None:
    """Resolve a free-text 'Artist - Title' query to its single best-match track."""
    candidates = resolve_candidates(client, query, limit=1)
    return candidates[0] if candidates else None


def format_mmss(seconds: int) -> str:
    seconds = int(seconds or 0)
    m, s = divmod(seconds, 60)
    return f"{m}:{s:02d}"
