"""Shared helpers for the yt-music-playlist skill.

Holds the shared runtime-state paths (auth file, lyrics cache), and small
wrappers around ytmusicapi used by the other scripts. Nothing in here is a
CLI entrypoint on its own.

Two directories, both overridable by environment variable:
- STATE_DIR ($YTM_STATE_DIR, default ~/.local/share/yt-music-playlist):
  disposable, per-machine state -- auth files, the catalog cache, audio
  models and scratch downloads.
- DATA_DIR ($YTM_DATA_DIR): durable data worth keeping and sharing between
  machines -- the lyrics cache and the audio feature, embedding and
  voice-verdict caches. Defaults to <data root>/yt-music-playlist when the
  private data repo is found (data_root(); see references/data-repo.md),
  else STATE_DIR ("legacy mode").

Reads (search, lookups, lyrics, playlists) go through an unauthenticated
ytmusicapi client: get_reader(). Only playlist writes need credentials:
get_writer(), which writes through the YouTube Data API by default.

Exclude lists (which playlists/tracks not to reuse) are protocol-specific,
so callers pass in their own `exclude_dir` rather than this module
hard-coding one.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import unicodedata
from pathlib import Path
from typing import Any, Mapping

from merge_keyed import dump_indented
from match import ambiguity_note, artist_in_query, artist_match, match_track, parse_duration, parse_query, rank_candidates


def default_state_dir(env: Mapping[str, str] = os.environ) -> Path:
    return Path(env.get("YTM_STATE_DIR") or Path.home() / ".local" / "share" / "yt-music-playlist").expanduser()


# --- The private data repo ---
# Personal data (exclude lists, plans, caches) lives in a separate private
# git repo, never in this public one. Its root carries a marker file.
DEFAULT_DATA_REPO_NAME = "personal-playlist-data"
DATA_ROOT_MARKER = ".ytm-data-root"
DATA_SUBDIR = "yt-music-playlist"


class DataRootError(RuntimeError):
    """$YTM_DATA_ROOT points somewhere that isn't a data root."""


def skills_repo_root(start: Path | None = None) -> Path | None:
    """The git checkout holding this file (a .git dir, or a worktree's .git
    file), following symlinks such as ~/.claude/skills/<skill>."""
    here = (start or Path(__file__)).resolve()
    for d in (here, *here.parents):
        if (d / ".git").exists():
            return d
    return None


def find_data_root(env: Mapping[str, str] = os.environ, start: Path | None = None,
                   home: Path | None = None) -> Path | None:
    """The data repo's root: the first of these holding DATA_ROOT_MARKER.
      1. $YTM_DATA_ROOT (must carry the marker, else DataRootError);
      2. <parent of the skills repo>/<name>, i.e. a sibling clone (local
         checkouts and worktrees; multi-repo cloud sessions);
      3. ~/<name>;
    where <name> is $YTM_DATA_REPO_NAME or "personal-playlist-data". None
    means legacy mode: data stays in the old per-machine paths."""
    explicit = env.get("YTM_DATA_ROOT")
    if explicit:
        root = Path(explicit).expanduser()
        if not (root / DATA_ROOT_MARKER).is_file():
            raise DataRootError(f"YTM_DATA_ROOT={explicit} has no {DATA_ROOT_MARKER} marker file; "
                                "point it at the data repo's root (see references/data-repo.md)")
        return root
    name = env.get("YTM_DATA_REPO_NAME") or DEFAULT_DATA_REPO_NAME
    candidates = []
    repo = skills_repo_root(start)
    if repo is not None:
        candidates.append(repo.parent / name)
    candidates.append((home or Path.home()) / name)
    return next((c for c in candidates if (c / DATA_ROOT_MARKER).is_file()), None)


def default_data_dir(env: Mapping[str, str] = os.environ, state_dir: Path | None = None,
                     data_root: Path | None = None) -> Path:
    if env.get("YTM_DATA_DIR"):
        return Path(env["YTM_DATA_DIR"]).expanduser()
    if data_root is not None:
        return data_root / DATA_SUBDIR
    return state_dir or default_state_dir(env)


STATE_DIR = default_state_dir()
DATA_ROOT = find_data_root()
DATA_DIR = default_data_dir(state_dir=STATE_DIR, data_root=DATA_ROOT)
AUTH_FILE = STATE_DIR / "browser.json"
LYRICS_CACHE_FILE = DATA_DIR / "lyrics-cache.json"


def ensure_state_dir() -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)


def ensure_data_dir() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)


def data_root() -> Path | None:
    """The private data repo's root, or None (legacy mode)."""
    return DATA_ROOT


def plans_dir(subdir: str = DATA_SUBDIR) -> Path:
    """Where a skill keeps its plan files: <data root>/<subdir>/plans, or
    /tmp in legacy mode."""
    return DATA_ROOT / subdir / "plans" if DATA_ROOT is not None else Path("/tmp")


def get_reader():
    """An unauthenticated YTMusic client for every read: search, artist and
    album lookups, watch playlists, lyrics, get_song and get_playlist (public
    and unlisted ids). Constructing it makes no network call.

    YTM_READ_AUTH=browser reads with the browser-cookie auth file instead, a
    temporary escape hatch for debugging a read that behaves differently
    logged in."""
    from ytmusicapi import YTMusic

    if os.environ.get("YTM_READ_AUTH") == "browser" and AUTH_FILE.exists():
        return YTMusic(str(AUTH_FILE))
    return _reader_class()()


class PlaylistUnreadable(LookupError):
    """A playlist that an unauthenticated read can't see."""


_READER_CLASS = None


def _reader_class():
    """YTMusic whose get_playlist says plainly when a playlist can't be read
    without logging in, instead of ytmusicapi's KeyError from an empty page.
    YouTube Music serves anonymous reads only public and unlisted playlists."""
    global _READER_CLASS
    if _READER_CLASS is None:
        from ytmusicapi import YTMusic

        class Reader(YTMusic):
            def get_playlist(self, playlistId, *args, **kwargs):  # noqa: N803 - ytmusicapi's name
                try:
                    return super().get_playlist(playlistId, *args, **kwargs)
                except KeyError:
                    raise PlaylistUnreadable(
                        f"can't read playlist {playlistId} without logging in: it's private or doesn't "
                        "exist. Reads are unauthenticated, so they see only public and unlisted "
                        "playlists; make it unlisted (or, locally, set YTM_READ_AUTH=browser).") from None

        _READER_CLASS = Reader
    return _READER_CLASS


# Back-compat alias: every read is unauthenticated now.
get_client = get_reader


class WriteRejected(RuntimeError):
    """YouTube Music answered a browser-cookie write without doing it."""


def _accepted(response: Any) -> None:
    """ytmusicapi returns a rejected write's response instead of raising."""
    status = response.get("status") if isinstance(response, dict) else response
    if "SUCCEEDED" not in str(status):
        raise WriteRejected(f"YouTube Music rejected the write: {str(response)[:200]}")


class BrowserWriter:
    """Playlist writes through ytmusicapi with browser-cookie auth
    (YTM_WRITER=browser): a local fallback for bulk writes, since it doesn't
    use the Data API's daily quota. Same interface as youtube_api.DataApiWriter, with
    setVideoId as the item id. It keeps the old write pattern: batch adds,
    and full-replace syncs (its reads lag its writes by seconds, so
    verify-and-repair can't work)."""

    diff_sync = False
    counts_units = False
    units_used = 0

    def __init__(self, auth_file: Path | str) -> None:
        from ytmusicapi import YTMusic

        self.yt = YTMusic(str(auth_file))

    def list_my_playlists(self) -> list[dict[str, Any]]:
        return [{"playlistId": p["playlistId"], "title": p["title"], "count": p.get("count")}
                for p in self.yt.get_library_playlists(limit=None)]

    def list_items(self, playlist_id: str) -> list[dict[str, Any]]:
        tracks = self.yt.get_playlist(playlist_id, limit=None).get("tracks") or []
        return [{"item_id": t.get("setVideoId"), "videoId": t.get("videoId"), "position": i,
                 "playlistId": playlist_id} for i, t in enumerate(tracks)]

    def create(self, title: str, description: str = "", privacy: str = "UNLISTED") -> str:
        created = self.yt.create_playlist(title=title, description=description, privacy_status=privacy)
        if not isinstance(created, str):
            raise WriteRejected(f"YouTube Music didn't create the playlist: {str(created)[:200]}")
        return created

    def add_all(self, playlist_id: str, video_ids: list[str], attempts: int = 3) -> None:
        """One batch add. It can transiently 409 right after create_playlist
        (observed empirically), so retry with backoff."""
        for attempt in range(1, attempts + 1):
            try:
                _accepted(self.yt.add_playlist_items(playlist_id, videoIds=video_ids, duplicates=True))
                return
            except Exception:  # noqa: BLE001
                if attempt == attempts:
                    raise
                time.sleep(2 * attempt)

    def insert(self, playlist_id: str, video_id: str, position: int | None = None) -> dict[str, Any]:
        self.add_all(playlist_id, [video_id])
        return {"item_id": None, "videoId": video_id, "position": position, "playlistId": playlist_id}

    def delete(self, item: dict[str, Any]) -> None:
        self.delete_all(item["playlistId"], [item])

    def delete_all(self, playlist_id: str, items: list[dict[str, Any]]) -> None:
        videos = [{"videoId": i["videoId"], "setVideoId": i["item_id"]} for i in items if i.get("item_id")]
        if videos:
            _accepted(self.yt.remove_playlist_items(playlist_id, videos))

    def move(self, item: dict[str, Any], position: int) -> None:
        raise NotImplementedError("the browser writer syncs by full replace, not moves")


def get_writer():
    """The client for playlist writes and for listing the account's own
    playlists. YTM_WRITER picks the backend:
      dataapi (default)  YouTube Data API v3 with an OAuth refresh token
                         (youtube_api.py; setup_auth.py --google)
      browser            ytmusicapi with browser cookies (browser.json): a
                         local fallback for writes too big for the quota
    Raises a clear error if that backend has no credentials."""
    backend = (os.environ.get("YTM_WRITER") or "dataapi").lower()
    if backend == "browser":
        if not AUTH_FILE.exists():
            raise FileNotFoundError(
                f"YTM_WRITER=browser, but there's no auth file at {AUTH_FILE}. Run scripts/setup_auth.py first.")
        return BrowserWriter(AUTH_FILE)
    if backend != "dataapi":
        raise ValueError(f"YTM_WRITER must be 'dataapi' or 'browser', not {backend!r}")
    import youtube_api

    return youtube_api.DataApiWriter.from_credentials()



# --- Command lines that take videoIds ---
# A videoId can start with "-" (e.g. -X4JPBx0Ez0), which argparse reads as an
# unknown option. parse_args_with_video_ids() shields such tokens so they
# work anywhere a track is expected: positionally, after an nargs option, or
# as an option's value.
_DASH_VIDEO_ID_RE = re.compile(r"^-[A-Za-z0-9_-]{10}$")
_SHIELD = "\x00"


def parse_args_with_video_ids(parser, argv: list[str] | None = None):
    """parser.parse_args(argv), accepting "-"-leading videoIds as values."""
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


# --- Candidate pools (playlists to draw tracks from, kept beside the exclude lists) ---

def _candidate_pools_file(pools_dir: Path | str) -> Path:
    return Path(pools_dir) / "candidate-playlists.json"


def load_candidate_pools(pools_dir: Path | str) -> list[dict[str, str]]:
    f = _candidate_pools_file(pools_dir)
    return json.loads(f.read_text()) if f.exists() else []


def save_candidate_pools(pools_dir: Path | str, entries: list[dict[str, str]]) -> None:
    Path(pools_dir).mkdir(parents=True, exist_ok=True)
    _candidate_pools_file(pools_dir).write_text(json.dumps(entries, indent=2, ensure_ascii=False) + "\n")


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
    ensure_data_dir()
    LYRICS_CACHE_FILE.write_text(dump_indented(cache))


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


# --- Track resolution ---
# Search results are fuzzy and their order shuffles between calls, so never
# trust the top hit: score every candidate with match.py and escalate (songs
# search -> videos search -> the artist's album tracklists) until one
# verifiably matches. Plans can pin a videoId to make a choice deterministic.
# See references/ytmusicapi-guide.md "Track resolution".
CATALOG_CACHE_FILE = STATE_DIR / "catalog-cache.json"
CATALOG_TTL_SECONDS = 7 * 24 * 3600
ALBUMS_PER_SAVE = 50  # so stopping a long run keeps most of what it fetched
VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
PLAN_ENTRY_KEYS = {"query", "videoId", "album", "duration", "note"}


def normalize_entry(entry: str | dict[str, Any]) -> dict[str, Any]:
    """A plan track entry, as {"query", "videoId", "album", "duration"}.

    Plain "Artist - Title" strings stay supported, and a bare 11-character
    videoId string pins that track. An object may pin an exact track with
    "videoId" (the query is then only checked, not searched) and/or give
    "album"/"duration" ("m:ss" or seconds) hints for an unpinned search.
    """
    if isinstance(entry, str):
        if VIDEO_ID_RE.match(entry):
            return {"query": None, "videoId": entry, "album": None, "duration": None}
        return {"query": entry, "videoId": None, "album": None, "duration": None}
    if not isinstance(entry, dict):
        raise ValueError(f"plan track entry must be a string or object, got {entry!r}")
    unknown = set(entry) - PLAN_ENTRY_KEYS
    if unknown:
        raise ValueError(f"unknown key(s) {sorted(unknown)} in plan track entry {entry!r}")
    if not entry.get("query") and not entry.get("videoId"):
        raise ValueError(f"plan track entry needs a \"query\" or a \"videoId\": {entry!r}")
    return {"query": entry.get("query"), "videoId": entry.get("videoId"), "album": entry.get("album"),
            "duration": parse_duration(entry.get("duration"))}


def entry_label(entry: str | dict[str, Any]) -> str:
    e = normalize_entry(entry)
    return e["query"] or e["videoId"]


def _candidate(query: str | None, r: dict[str, Any], source: str, album: str | None = None) -> dict[str, Any]:
    artists = [a["name"] for a in r.get("artists") or [] if a.get("name")]
    alb = r.get("album")
    if isinstance(alb, dict):
        alb = alb.get("name")
    dur = r.get("duration_seconds")
    if dur is None and (r.get("duration") or r.get("length")):
        try:
            dur = parse_duration(r.get("duration") or r.get("length"))
        except ValueError:
            dur = None
    return {
        "query": query,
        "videoId": r.get("videoId"),
        "title": r.get("title"),
        "artist": artists[0] if artists else "Unknown",
        "artists": artists,
        "album": alb or album,
        "duration_seconds": dur,
        "matched_filter": source,
    }


def _search(client, query: str, filt: str) -> list[dict[str, Any]]:
    # ytmusicapi returns a full page (~20) regardless of a small limit, and
    # the right track is often not first -- so keep them all.
    try:
        results = client.search(query, filter=filt, limit=20)
    except Exception:  # noqa: BLE001
        return []
    return [_candidate(query, r, filt) for r in results if r.get("videoId")]


def _load_catalog_cache() -> dict[str, Any]:
    try:
        cache = json.loads(CATALOG_CACHE_FILE.read_text())
    except (FileNotFoundError, ValueError):
        return {"artists": {}, "albums": {}}
    # Albums saved before "unavailable" was recorded count as not cached.
    cache["albums"] = {b: a for b, a in cache["albums"].items() if "unavailable" in a}
    return cache


def _save_catalog_cache(cache: dict[str, Any]) -> None:
    """Write `cache`, first adding to it what other scripts have saved since
    it was loaded. The file is replaced whole, so no one reads half of it."""
    ensure_state_dir()
    saved = _load_catalog_cache()
    cache["albums"] = {**saved["albums"], **cache["albums"]}
    for artist_id, entry in saved["artists"].items():
        if entry["fetched"] > cache["artists"].get(artist_id, {}).get("fetched", 0):
            cache["artists"][artist_id] = entry
    tmp = CATALOG_CACHE_FILE.with_name(f"{CATALOG_CACHE_FILE.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(cache, ensure_ascii=False) + "\n")
    tmp.replace(CATALOG_CACHE_FILE)


def _find_artist_ids(client, artist: str) -> list[str]:
    try:
        results = client.search(artist, filter="artists", limit=5)
    except Exception:  # noqa: BLE001
        return []
    return [r["browseId"] for r in results
            if r.get("browseId") and artist_match(artist, [r.get("artist") or ""])[0] in ("primary", "close")]


def catalog_candidates(client, query: str, artists: list[str] = ()) -> list[dict[str, Any]]:
    """Every track on the query artist's albums and singles (all artists whose
    name matches, e.g. two "Max Cooper" channels). A query without " - "
    names no artist by itself: then `artists` (names already known to occur
    in it) are used instead. Slow on first use for a big catalog (~100
    releases, a few seconds in parallel); release lists are cached for a week
    and album tracklists indefinitely in CATALOG_CACHE_FILE."""
    q_artist, _ = parse_query(query)
    names = [q_artist] if q_artist else list(artists)
    if not names:
        return []
    cache = _load_catalog_cache()
    now = time.time()
    release_ids: list[str] = []
    artist_ids = dict.fromkeys(i for name in names for i in _find_artist_ids(client, name))
    for artist_id in artist_ids:
        cached = cache["artists"].get(artist_id)
        if cached and now - cached["fetched"] < CATALOG_TTL_SECONDS:
            release_ids += cached["releases"]
            continue
        try:
            art = client.get_artist(artist_id)
            releases: list[dict] = []
            for key in ("albums", "singles"):
                sec = art.get(key) or {}
                if sec.get("params") and sec.get("browseId"):
                    releases += client.get_artist_albums(sec["browseId"], sec["params"], limit=None)
                else:
                    releases += sec.get("results") or []
        except Exception:  # noqa: BLE001
            continue
        ids = [r["browseId"] for r in releases if r.get("browseId")]
        cache["artists"][artist_id] = {"fetched": now, "releases": ids}
        release_ids += ids

    missing = _fetch_albums(client, release_ids, cache)
    if missing or release_ids:
        _save_catalog_cache(cache)

    out: list[dict[str, Any]] = []
    for browse_id in dict.fromkeys(release_ids):
        album = cache["albums"].get(browse_id)
        for t in (album or {}).get("tracks", []):
            out.append(_candidate(query, t, "catalog", album=album.get("title")))
    return out


def _fetch_albums(client, browse_ids, cache: dict[str, Any], label: str | None = None) -> list[str]:
    """Add the tracklists the catalog cache lacks to it, saving every
    ALBUMS_PER_SAVE; the caller saves the rest. Returns the ids it tried to fetch."""
    from concurrent.futures import ThreadPoolExecutor

    missing = [b for b in dict.fromkeys(browse_ids) if b not in cache["albums"]]

    def fetch(browse_id: str):
        try:
            album = client.get_album(browse_id)
        except Exception:  # noqa: BLE001
            return browse_id, None
        tracks = album.get("tracks") or []
        return browse_id, {"title": album.get("title"), "tracks": [
            {"videoId": t.get("videoId"), "title": t.get("title"),
             "artists": [{"name": a.get("name")} for a in t.get("artists") or []],
             "duration_seconds": t.get("duration_seconds")}
            for t in tracks if t.get("videoId")],
            # What can't be played, and how many of "tracks" come before it.
            "unavailable": [{"title": t["title"], "after": sum(1 for u in tracks[:i] if u.get("videoId"))}
                            for i, t in enumerate(tracks) if t.get("title") and not t.get("videoId")]}

    if missing:
        tick = progress(label, len(missing)) if label else None
        with ThreadPoolExecutor(max_workers=8) as pool:
            for n, (browse_id, data) in enumerate(pool.map(fetch, missing), 1):
                if data is not None:
                    cache["albums"][browse_id] = data
                if n % ALBUMS_PER_SAVE == 0:
                    _save_catalog_cache(cache)
                if tick:
                    tick()
    return missing


def album_tracklists(client, browse_ids) -> dict[str, dict[str, Any]]:
    """{"title", "tracks", "unavailable"} by album browseId, from the catalog
    cache or fetched; albums that can't be read are left out. "unavailable" is
    [{"title", "after": how many of "tracks" come before it}], what can't be played."""
    ids = list(dict.fromkeys(browse_ids))
    cache = _load_catalog_cache()
    if _fetch_albums(client, ids, cache, "fetched album tracklists"):
        _save_catalog_cache(cache)
    return {b: cache["albums"][b] for b in ids if b in cache["albums"]}


def lookup_video(client, video_id: str) -> dict[str, Any] | None:
    """Metadata (title, artists, album, length) for one videoId, from its
    watch playlist, else (no album) from get_song()."""
    try:
        tracks = client.get_watch_playlist(videoId=video_id, limit=1).get("tracks") or []
    except Exception:  # noqa: BLE001
        tracks = []
    track = next((t for t in tracks if t.get("videoId") == video_id), None)
    if track is None:
        return _lookup_song(client, video_id)
    cand = _candidate(None, track, "pinned")
    if track.get("videoType") and track["videoType"] != "MUSIC_VIDEO_TYPE_ATV":
        cand["video_type"] = "video"
    return cand


LOOKUP_WORKERS = 6


def progress(label: str, total: int, every: int = 25):
    """A tick() to call after each of `total` steps. It prints a running count
    to stderr every `every` steps, and nothing for a short job."""
    done = 0

    def tick() -> None:
        nonlocal done
        done += 1
        if total > every and (done % every == 0 or done == total):
            print(f"{label}: {done}/{total}", file=sys.stderr, flush=True)

    return tick


def lookup_videos(client, video_ids) -> dict[str, dict[str, Any] | None]:
    """lookup_video() for many videoIds, a few at a time, by videoId."""
    from concurrent.futures import ThreadPoolExecutor

    ids = list(dict.fromkeys(video_ids))
    tick = progress("looked up videoIds", len(ids))
    out: dict[str, dict[str, Any] | None] = {}
    with ThreadPoolExecutor(max_workers=LOOKUP_WORKERS) as pool:
        for video_id, track in zip(ids, pool.map(lambda v: lookup_video(client, v), ids)):
            out[video_id] = track
            tick()
    return out


def pinned_ids(entries) -> list[str]:
    """The videoIds pinned by plan track entries; invalid entries are skipped
    (resolving them reports the problem)."""
    ids = []
    for entry in entries:
        try:
            ids.append(normalize_entry(entry)["videoId"])
        except ValueError:
            continue
    return [i for i in ids if i]


_TOPIC_SUFFIX = re.compile(r"\s+-\s+Topic$")


def _lookup_song(client, video_id: str) -> dict[str, Any] | None:
    try:
        details = (client.get_song(video_id) or {}).get("videoDetails") or {}
    except Exception:  # noqa: BLE001
        return None
    if details.get("videoId") != video_id:
        return None
    seconds = details.get("lengthSeconds")
    r = {"videoId": video_id, "title": details.get("title"),
         "artists": [{"name": _TOPIC_SUFFIX.sub("", details.get("author") or "")}],
         "duration_seconds": int(seconds) if seconds else None}
    return _candidate(None, r, "pinned")


def resolve_candidates(client, query: str, limit: int = 5, album: str | None = None,
                       duration: int | None = None, deep: bool = False) -> list[dict[str, Any]]:
    """Ranked candidates for an "Artist - Title" query, best first, each with a
    "match" verdict (see match.py).

    Searches "songs"; if nothing there verifiably matches (status "ok"), adds
    the artist's catalog (album tracklists), then "videos" results (some
    tracks are only catalogued as videos). deep=True
    always includes the catalog, e.g. to audition every release of a title.
    De-duplicated by videoId.
    """
    pool: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(cands: list[dict[str, Any]]) -> list[dict[str, Any]]:
        for c in cands:
            if c["videoId"] not in seen:
                seen.add(c["videoId"])
                pool.append(c)
        return rank_candidates(query, pool, album, duration)

    def verified() -> bool:
        return bool(ranked) and ranked[0]["match"]["status"] == "ok"

    ranked = add(_search(client, query, "songs"))
    if deep or not verified():
        # For a dash-less query ("Tibetan Eclipse Thunder Bliss"), the artists
        # to look through are those of results whose name the query contains.
        named = list(dict.fromkeys(a for c in pool for a in c["artists"] if artist_in_query(query, a)))
        ranked = add(catalog_candidates(client, query, named[:2]))
    if not verified():
        ranked = add(_search(client, query, "videos"))
    return ranked[:limit] if limit else ranked


def resolve_entry(client, entry: str | dict[str, Any],
                  lookups: Mapping[str, dict[str, Any] | None] | None = None) -> dict[str, Any] | None:
    """Resolve one plan entry to a track dict with a "match" verdict.

    match["status"]: "ok" | "close" | "mismatch" | "pinned" (an explicit
    videoId -- trusted, but any disagreement with the query is noted, and
    match["query_status"] holds the query check's own status).
    match["notes"] can include an ambiguity warning when equally good
    versions of different lengths exist. None if nothing was found at all.

    lookups: lookup_videos() results for the pinned ids, when resolving many
    entries; an id that isn't in it is looked up here.
    """
    e = normalize_entry(entry)
    if e["videoId"]:
        if lookups is not None and e["videoId"] in lookups:
            track = lookups[e["videoId"]]
            track = dict(track) if track else None  # an id can be in a plan twice
        else:
            track = lookup_video(client, e["videoId"])
        if track is None:
            return None
        track["query"] = e["query"]
        verdict = match_track(e["query"], track, e["album"], e["duration"]) if e["query"] else None
        notes = []
        if verdict and verdict["status"] != "ok":
            notes = [f"pinned despite: {p}" for p in verdict["problems"]] + verdict["notes"]
        track["match"] = {"status": "pinned", "score": None, "problems": [], "notes": notes,
                          "query_status": verdict["status"] if verdict else None}
        return track

    ranked = resolve_candidates(client, e["query"], limit=0, album=e["album"], duration=e["duration"])
    if not ranked:
        return None
    best = ranked[0]
    note = ambiguity_note(ranked)
    if note:
        best["match"]["notes"].append(note)
    best["alternatives"] = [
        {k: c.get(k) for k in ("videoId", "artist", "title", "album", "duration_seconds")} | {"status": c["match"]["status"]}
        for c in ranked[1:4]
    ]
    return best


def resolve_track(client, query: str | dict[str, Any]) -> dict[str, Any] | None:
    """Back-compat alias of resolve_entry()."""
    return resolve_entry(client, query)


def format_mmss(seconds: int) -> str:
    seconds = int(seconds or 0)
    m, s = divmod(seconds, 60)
    return f"{m}:{s:02d}"
