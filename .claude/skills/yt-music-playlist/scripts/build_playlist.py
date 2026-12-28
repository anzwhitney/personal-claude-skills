#!/usr/bin/env python3
"""Resolve a curated track plan, validate it, and (optionally) create the
YouTube Music playlist.

This script does NOT choose tracks -- that's done by Claude during curation.
Its job is mechanical: resolve queries to real tracks, enforce whatever
protocol rules apply (segment timing, artist diversity, vocal policy),
report a timeline, and create/sync the playlist once approved.

All protocol-specific policy (segment names + targets, tolerance, artist
diversity caps, vocal-detection mode, total-length boundary) comes from an
optional --protocol JSON config -- see references/protocol-config.md for
the schema. Without --protocol, the plan is built as an unconstrained flat
playlist: any phase/segment names are accepted, no timing or diversity
checks run, and vocal detection is off.

No-reuse tracking (never adding a track already used in a prior playlist,
or one permanently banned) is opt-in -- omit both --exclude-dir and a
protocol's "exclude_dir" for a one-off playlist with no such tracking. Turn
it on when the user asks not to repeat tracks across playlists, or bake a
fixed "exclude_dir" into a --protocol so a consumer never has to pass
--exclude-dir itself (e.g. ketamine-infusion-playlist always does this).
--exclude-dir on the command line overrides a protocol's "exclude_dir" if
both are given. See references/exclude-lists.md.

Plan file format (JSON):
{
  "title": "My Playlist -- 2026-07-14",
  "phases": [
    {"name": "Build", "tracks": ["Artist - Title", ...]},
    {"name": "Peak", "tracks": [...]},
    {"name": "Wind-down", "tracks": [...]}
  ],
  "vocal_ok": ["Artist - Title"]
}
A track entry is an "Artist - Title" string, a bare videoId string (an
exact track, looked up rather than searched), or an object:
  {"query": "Artist - Title", "videoId": "DUsUQCrXYYY"}   pin an exact track
  {"query": "Artist - Title", "album": "...", "duration": "4:39"}   search hints
Every resolved track is checked against its query (artist and title, accents
and "(Remaster)"/"(feat. ...)" ignored). A MISMATCH is a blocking issue; pin
the intended videoId to fix or explicitly accept it. A dry-run writes each
verified track's videoId back into the plan file, and a create or sync
every track's it used, so the live run and later syncs use exactly the
tracks that were checked (--no-pin leaves the plan file alone). Approximate
matches aren't pinned on a dry-run: check them, then pin.
"phases" and "segments" are accepted interchangeably as the top-level key.
Segment names must match a --protocol's segments, if one was given.
"target_seconds" on a phase entry overrides the protocol's target for that
segment.

Usage:
    python3 build_playlist.py --list-playlists
    python3 build_playlist.py --protocol protocol.json --plan plan.json --dry-run
    python3 build_playlist.py --protocol protocol.json --plan plan.json --dry-run --no-lyrics-check
    python3 build_playlist.py --protocol protocol.json --plan plan.json --dry-run --no-audio-check
    python3 build_playlist.py --protocol protocol.json --plan plan.json --dry-run --no-pin
    python3 build_playlist.py --protocol protocol.json --plan plan.json
    python3 build_playlist.py --show PLxxxx
    python3 build_playlist.py --protocol protocol.json --sync PLxxxx --plan plan.json --dry-run
    python3 build_playlist.py --protocol protocol.json --sync PLxxxx --plan plan.json
    python3 build_playlist.py --protocol protocol.json --sync PLxxxx --plan plan.json --full-replace

    # Opt-in no-reuse tracking (add --exclude-dir DIR to any of the above too,
    # or bake "exclude_dir" into --protocol and drop --exclude-dir entirely):
    python3 build_playlist.py --exclude-dir DIR --add-exclude PLxxxx PLyyyy
    python3 build_playlist.py --exclude-dir DIR --remove-exclude PLxxxx
    python3 build_playlist.py --exclude-dir DIR --add-exclude-track "Artist - Title" [...]
    python3 build_playlist.py --exclude-dir DIR --list-exclude-tracks
    python3 build_playlist.py --exclude-dir DIR --finalize PLxxxx

    # Candidate pools (playlists to draw tracks from), kept beside the exclude lists:
    python3 build_playlist.py --protocol protocol.json --list-pools
    python3 build_playlist.py --protocol protocol.json --add-pool PLxxxx --note "what's in it"
    python3 build_playlist.py --protocol protocol.json --remove-pool PLxxxx

    # Unavailable (removed/blocked) tracks:
    python3 build_playlist.py --check-availability PLxxxx [PLyyyy ...]
    python3 build_playlist.py --protocol protocol.json --check-availability    # pools + finished playlists
    python3 build_playlist.py --protocol protocol.json --prune-unavailable --dry-run   # candidate pools

Reads (and so every --dry-run, --show and --check-availability) need no
credentials. Live writes go through the YouTube Data API (YTM_WRITER=dataapi,
the default; see setup_auth.py --google) at 50 quota units per track added,
removed or moved, out of 10,000 a day; a live run prints what it used, and
a --sync dry-run lists its edits and their cost. Writes estimated over
YTM_QUOTA_WARN_UNITS (default 5000) print a warning first.
YTM_WRITER=browser writes with browser cookies instead, which uses no quota:
a fallback for playlists too big for one day's quota, on a home machine only.

A successful --plan create does NOT mean the playlist is done -- listen to it
first. If using --exclude-dir, the playlist is deliberately left out of the
exclude-list until you run --finalize on it. Use --show to inspect a live
playlist and --sync to reconcile it to an edited plan.json in the meantime.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time
from datetime import date
from pathlib import Path

import ytm
from ytm import (
    add_to_exclude_list,
    add_to_exclude_tracks,
    check_vocals,
    UsedTracks,
    format_mmss,
    get_reader,
    PlaylistUnreadable,
    WriteRejected,
    get_used_tracks,
    get_writer,
    is_likely_vocal_title,
    load_candidate_pools,
    load_exclude_list,
    load_exclude_tracks,
    lookup_videos,
    VIDEO_ID_RE,
    entry_label,
    normalize_entry,
    parse_args_with_video_ids,
    pinned_ids,
    progress,
    remove_from_exclude_list,
    resolve_entry,
    save_candidate_pools,
)
from sync_ops import apply_ops, describe, plan_sync_ops
from youtube_api import (
    CredentialsError, DAILY_QUOTA_UNITS, DataApiError, QuotaExceeded, UNIT_COSTS, estimate_units, quota_note,
)


DEFAULT_PROTOCOL = {
    "segments": [],
    "total_target_seconds": None,
    "phase_tolerance_seconds": 90,
    "diversity": None,
    "vocal_policy": {"mode": "off"},
    "title_prefix": None,
    "privacy_status": "UNLISTED",
    "description": "Generated by yt-music-playlist skill.",
    "exclude_dir": None,
    "data_subdir": None,
    "audio_policy": None,
    "candidate_playlists": [],
}

# Filled in under a protocol's "audio_policy" block; a threshold set to None
# turns that check off. See references/audio-analysis.md.
AUDIO_POLICY_DEFAULTS = {
    "voice_flag_frac": 0.35,
    "max_loudness_rise_lu": None,
    "max_arousal_jump": None,
    "max_tempo_ratio": None,
    "min_bpm_confidence": 1.5,
    "arc_metric": "arousal",
    "arc_tolerance": 1.0,
    "arc_min_correlation": 0.3,
    "playback_normalization_lufs": -14.0,
}

BLOCKING_MARKERS = ("NOT FOUND", "ALREADY USED", "DUPLICATE", "TOTAL", "STARTS AT/AFTER BOUNDARY", "HAS VOCALS",
                    "MISMATCH", "INVALID ENTRY")


def load_protocol(path: str | None) -> dict:
    """Load a protocol config, filling in defaults for any missing top-level
    keys (including a default-off vocal_policy) so callers never need to
    guard against absent keys."""
    protocol = dict(DEFAULT_PROTOCOL)
    protocol["vocal_policy"] = dict(DEFAULT_PROTOCOL["vocal_policy"])
    if path:
        loaded = json.loads(Path(path).read_text())
        protocol.update({k: v for k, v in loaded.items() if k != "vocal_policy"})
        if "vocal_policy" in loaded:
            protocol["vocal_policy"].update(loaded["vocal_policy"])
    if protocol.get("audio_policy") is not None:
        protocol["audio_policy"] = {**AUDIO_POLICY_DEFAULTS, **protocol["audio_policy"]}
    return protocol


def resolve_exclude_dir(cli_value: str | None, protocol: dict, protocol_path: str | None) -> tuple[str | None, str | None]:
    """Pick the effective exclude-dir and say where it came from:
      1. --exclude-dir on the command line ("--exclude-dir");
      2. <data root>/<protocol "data_subdir">, when the private data repo
         is found ("data repo"; see references/data-repo.md);
      3. the protocol's "exclude_dir" ("legacy"), a per-machine path;
      4. (None, None): no-reuse tracking stays off.

    A protocol's exclude_dir may use "~" or env vars, and if it's still a
    relative path after expanding those, it's resolved against the
    protocol file's own directory (not the current working directory) so a
    consumer's protocol.json can point at a sibling path portably.
    """
    if cli_value:
        return os.path.expanduser(os.path.expandvars(cli_value)), "--exclude-dir"

    root, subdir = ytm.data_root(), protocol.get("data_subdir")
    if root is not None and subdir:
        return str(root / subdir), "data repo"

    raw = protocol.get("exclude_dir")
    if not raw:
        return None, None
    expanded = os.path.expanduser(os.path.expandvars(raw))
    if not os.path.isabs(expanded) and protocol_path:
        expanded = os.path.join(os.path.dirname(os.path.abspath(protocol_path)), expanded)
    return expanded, "legacy"


_PLAYLIST_ID_RE = re.compile(r"^[A-Za-z0-9_-]{10,}$")


def parse_playlist_id(arg: str) -> str:
    """A playlist id from a bare id or any music.youtube.com / youtube.com
    URL carrying list= (e.g. a phone's share link). Raises ValueError
    otherwise."""
    from urllib.parse import parse_qs, urlparse

    arg = arg.strip()
    if _PLAYLIST_ID_RE.match(arg):
        return arg
    url = urlparse(arg if "://" in arg else f"https://{arg}")
    host = (url.hostname or "").lower()
    if host == "youtu.be" or host == "youtube.com" or host.endswith(".youtube.com"):
        ids = parse_qs(url.query).get("list") or []
        if ids and _PLAYLIST_ID_RE.match(ids[0]):
            return ids[0]
    raise ValueError(f"not a playlist id or a YouTube (Music) playlist URL: {arg!r}")


def in_cloud() -> bool:
    return os.environ.get("CLAUDE_CODE_REMOTE") == "true"


CLOUD_NO_DATA_ROOT = (
    "this cloud session has no private data repo (personal-playlist-data), so the no-reuse "
    "lists from past sessions aren't here")


def blocking_issues(issues: list[str]) -> list[str]:
    return [i for i in issues if any(m in i for m in BLOCKING_MARKERS)]


def _make_writer(writer_factory=None):
    """Build the playlist writer only when a live write is about to happen,
    so dry-runs and reads never need credentials."""
    return (writer_factory or get_writer)()


def cmd_list_playlists(writer_factory=None) -> int:
    print(json.dumps(_make_writer(writer_factory).list_my_playlists(), indent=2, ensure_ascii=False))
    return 0


DEFAULT_QUOTA_WARN_UNITS = 5000


def _browser_writer() -> bool:
    return (os.environ.get("YTM_WRITER") or "").lower() == "browser"


def _create_units(tracks: int) -> int:
    return UNIT_COSTS["insert"] * (1 + tracks) + UNIT_COSTS["list"]


def _multi_day_note(units: int) -> str | None:
    """How to do a write too big for one day's quota, or None if it fits or
    the browser writer, which uses none, is selected."""
    if units <= DAILY_QUOTA_UNITS or _browser_writer():
        return None
    days = math.ceil(units / DAILY_QUOTA_UNITS)
    return (f"That's more than one day's quota, so it takes about {days} days. The first live run stops when the "
            "quota runs out, keeping the tracks added so far. After each midnight Pacific, run --sync PLAYLIST_ID "
            "with the same plan to add the rest (never a second create, and not --full-replace).\n"
            "Or do it in one go, on your own computer only: put YTM_WRITER=browser before the command. It writes "
            "with browser cookies and uses no quota (ytmusicapi-guide.md, \"Browser-cookie writes\").")


def _warn_if_costly(writer, units: int) -> None:
    """Warn (never block) before a write expected to spend a big share of
    the day's Data API quota."""
    limit = int(os.environ.get("YTM_QUOTA_WARN_UNITS") or DEFAULT_QUOTA_WARN_UNITS)
    if getattr(writer, "counts_units", False) and units > limit:
        print(f"warning: this write is estimated at {quota_note(units)} Data API units, over "
              f"YTM_QUOTA_WARN_UNITS={limit}. The quota resets at midnight Pacific time.", file=sys.stderr)


def _report_units(writer) -> None:
    if getattr(writer, "counts_units", False):
        print(f"Data API units used: {quota_note(writer.units_used)}")


# Measured live: a list read right after a write misses it every time, is
# usually right within 0.5-1.3 s, and can flip back to the old view until
# about 2 s after the write.
VERIFY_READS = 6
VERIFY_INTERVAL_SECONDS = 2


def _read_until(writer, playlist_id: str, target: list[str]) -> tuple[list[dict], bool]:
    """Re-read the playlist until it matches target, for up to ~10 s.
    Returns (items, settled): the last read, and whether the last two reads
    agreed (or it matched)."""
    previous = None
    for attempt in range(VERIFY_READS):
        if attempt:
            time.sleep(VERIFY_INTERVAL_SECONDS)
        items = writer.list_items(playlist_id)
        if [i["videoId"] for i in items] == target:
            return items, True
        ids = [i["item_id"] for i in items]
        settled = ids == previous
        previous = ids
    return items, settled


def _verify_order(writer, playlist_id: str, target: list[str]) -> bool:
    """Re-read the playlist and repair its order with the fewest edits. The
    Data API can land rapid inserts out of order. Writers whose reads lag
    their writes for longer (diff_sync False) aren't checked.

    Repairing from a stale view would re-insert tracks that did land
    (duplicates), so edit only once repeated reads agree on a wrong order."""
    if not writer.diff_sync:
        return True
    items, settled = _read_until(writer, playlist_id, target)
    if [i["videoId"] for i in items] == target:
        return True
    if settled:
        ops = plan_sync_ops(items, target)
        print(f"Playlist order differs from the plan; repairing with {len(ops)} edit(s).")
        apply_ops(writer, playlist_id, ops)
        items, _ = _read_until(writer, playlist_id, target)
        if [i["videoId"] for i in items] == target:
            return True
    print(f"warning: {playlist_id} still doesn't match the plan's order; check it with --show and "
          "re-run --sync.", file=sys.stderr)
    return False


def candidate_pools(protocol: dict, exclude_dir: str | None) -> list[dict]:
    """The playlists to draw tracks from: those saved with --add-pool beside
    the exclude lists, plus any in the protocol's "candidate_playlists"."""
    pools = {p["id"]: p for p in protocol.get("candidate_playlists") or []}
    pools.update((p["id"], p) for p in (load_candidate_pools(exclude_dir) if exclude_dir else []))
    return list(pools.values())


def cmd_list_pools(pools: list[dict]) -> int:
    for p in pools:
        print(f"{p['id']}  {p.get('name', '?')}" + (f"\n    {p['note']}" if p.get("note") else ""))
    print(f"{len(pools)} candidate pool(s).")
    return 0


def cmd_add_pool(client, exclude_dir: str, playlist_ids: list[str], note: str | None) -> int:
    """Save pools, or update the name and note of ones already saved. A
    playlist in the exclude-list is refused: its tracks can't be reused."""
    pools = {p["id"]: p for p in load_candidate_pools(exclude_dir)}
    excluded = {e["id"] for e in load_exclude_list(exclude_dir)}
    refused = 0
    for pid in playlist_ids:
        if pid in excluded:
            print(f"NOT ADDED: {pid} is in the exclude-list, so none of its tracks can be used "
                  "(--remove-exclude it first if that's a mistake)")
            refused += 1
            continue
        entry = {**pools.get(pid, {}), "id": pid, "name": client.get_playlist(pid, limit=1).get("title", pid)}
        if note:
            entry["note"] = note
        print(f"{'Updated' if pid in pools else 'Added'} candidate pool: {pid} ({entry['name']!r})")
        pools[pid] = entry
    if refused < len(playlist_ids):
        save_candidate_pools(exclude_dir, list(pools.values()))
        print("To have its tracks analysed at home: analyze_tracks.py --queue --pools --protocol PROTOCOL_JSON. "
              "Then datarepo.sh save.")
    return 2 if refused else 0


def cmd_remove_pool(exclude_dir: str, protocol: dict, playlist_ids: list[str]) -> int:
    saved = load_candidate_pools(exclude_dir)
    kept = [p for p in saved if p["id"] not in playlist_ids]
    if len(kept) < len(saved):
        save_candidate_pools(exclude_dir, kept)
    missing = 0
    fixed = {p["id"] for p in protocol.get("candidate_playlists") or []}
    for pid in playlist_ids:
        if pid in fixed:
            print(f"{pid} is in the protocol's candidate_playlists; remove it there")
            missing += 1
        elif any(p["id"] == pid for p in saved):
            print(f"Removed candidate pool: {pid} (the playlist itself is unchanged)")
        else:
            print(f"Not a candidate pool: {pid}")
            missing += 1
    return 2 if missing else 0


def _refuse_pools(playlist_ids: list[str], pool_ids: set[str]) -> bool:
    pools = [pid for pid in playlist_ids if pid in pool_ids]
    if pools:
        print(f"Refusing: {', '.join(pools)} is a candidate pool, and excluding it would ban the tracks set "
              "aside to use (--remove-pool it first if it isn't one any more). Nothing was added.", file=sys.stderr)
    return bool(pools)


def cmd_add_exclude(client, exclude_dir: str, playlist_ids: list[str], pool_ids: set[str] = frozenset()) -> int:
    if _refuse_pools(playlist_ids, pool_ids):
        return 2
    for pid in playlist_ids:
        playlist = client.get_playlist(pid, limit=1)
        name = playlist.get("title", pid)
        add_to_exclude_list(exclude_dir, pid, name)
        print(f"Added to exclude-list: {pid} ({name!r})")
    return 0


def cmd_remove_exclude(exclude_dir: str, playlist_ids: list[str]) -> int:
    remaining = remove_from_exclude_list(exclude_dir, playlist_ids)
    print(f"Removed (if present): {', '.join(playlist_ids)}")
    print(f"{len(remaining)} entries remain in the exclude-list.")
    return 0


def cmd_add_exclude_track(client, exclude_dir: str, queries: list[str]) -> int:
    for q in queries:
        track = resolve_entry(client, {"videoId": q} if VIDEO_ID_RE.match(q) else q)
        if track is None:
            print(f"NOT FOUND (not added): {q!r}")
            continue
        if track["match"]["status"] == "mismatch":
            print(f"MISMATCH (not added): {q!r} resolved to {_resolved_name(track)} "
                  f"[{track['videoId']}]: {'; '.join(track['match']['problems'])}. "
                  "Pass the intended track's videoId instead.")
            continue
        name = f"{track['artist']} - {track['title']}"
        add_to_exclude_tracks(exclude_dir, track["videoId"], name, track.get("duration_seconds"))
        print(f"Added to track exclude-list: {track['videoId']} ({name!r})")
    return 0


def cmd_list_exclude_tracks(exclude_dir: str) -> int:
    print(json.dumps(load_exclude_tracks(exclude_dir), indent=2, ensure_ascii=False))
    return 0


def _in_vocal_exception_slot(track: dict, last_track: dict, vocal_policy: dict) -> bool:
    exception_after = vocal_policy.get("exception_after_seconds")
    return (
        vocal_policy.get("exception_slot") == "last" and exception_after is not None
        and track is last_track and (track["start_seconds"] or 0) >= exception_after
    )


def _apply_vocal_checks(
    client,
    resolved_phases: list[dict],
    issues: list[str],
    check_lyrics: bool,
    vocal_ok_queries: set[str],
    vocal_policy: dict,
) -> None:
    """Enforce a protocol's vocal policy across the whole resolved playlist.

    vocal_policy: {"mode": "off" | "flag" | "block",
                   "exception_after_seconds": int | None,
                   "exception_slot": "last" | None}
    "off" skips all vocal work. "block" treats confirmed lyrics as a hard
    block (unless the track is in the allowed exception slot, or the query
    is manually cleared via the plan's "vocal_ok" list); "flag" reports the
    same signals as advisory-only, never blocking.
    """
    mode = vocal_policy.get("mode", "off")
    if mode == "off":
        return

    exception_after = vocal_policy.get("exception_after_seconds")

    all_tracks = [(phase, track) for phase in resolved_phases for track in phase["tracks"]]
    if not all_tracks:
        return
    last_track = all_tracks[-1][1]

    checked = progress("checked lyrics", len(all_tracks) if check_lyrics else 0)
    for phase, track in all_tracks:
        label = f"{track['artist']} - {track['title']!r} at {format_mmss(track['start_seconds'])}"
        override = track.get("query") in vocal_ok_queries or track["videoId"] in vocal_ok_queries
        allowed_vocal_slot = _in_vocal_exception_slot(track, last_track, vocal_policy)

        has_lyrics = check_vocals(client, track["videoId"]) if check_lyrics and track["videoId"] else None
        checked()

        if has_lyrics is True:
            if override:
                issues.append(f"[{phase['name']}] vocal_ok override (confirmed lyrics ignored): {label}")
            elif allowed_vocal_slot:
                issues.append(f"[{phase['name']}] vocal closer (allowed, starts >= {format_mmss(exception_after)}): {label}")
            elif mode == "block":
                issues.append(f"[{phase['name']}] HAS VOCALS (instrumental rule): {label}")
            else:  # flag
                issues.append(f"[{phase['name']}] vocals detected (advisory): {label}")
        elif has_lyrics is None and check_lyrics:
            issues.append(f"[{phase['name']}] could not verify lyrics (advisory): {label}")

        if is_likely_vocal_title(track) and has_lyrics is not True and not override:
            note = "likely vocal (title)" if allowed_vocal_slot else "likely vocal (title) -- verify before use"
            issues.append(f"[{phase['name']}] {note}: {label}")


def _apply_audio_checks(
    resolved_phases: list[dict],
    issues: list[str],
    segment_configs: dict[str, dict],
    vocal_ok_queries: set[str],
    vocal_policy: dict,
    audio_policy: dict,
) -> None:
    """Analyze every resolved track's audio (cache-first) and add advisory
    issues: audible voice, abrupt transitions, and segments whose intensity
    arc runs against the protocol's per-segment "arc". Attaches each track's
    features as track["audio"] for the timeline. Never produces a blocking
    issue -- these are listening aids, not rules."""
    import audio_queue
    from audio import FeatureSource, audio_unavailable_reason, is_preview, transition, voice_verdict

    all_tracks = [(phase, track) for phase in resolved_phases for track in phase["tracks"]]
    if not all_tracks:
        return
    source = FeatureSource()
    misses = {t["videoId"] for _, t in all_tracks if not _cached(t["videoId"])}
    # Cached features need no audio dependencies, so a missing install only
    # costs the uncached tracks.
    reason = audio_unavailable_reason() if misses else None
    if reason:
        issues.append(f"{reason}; {len(misses)} uncached track(s) left unanalyzed")
    elif misses:
        print(f"Analyzing audio for {len(misses)} uncached track(s) (~15s each)...", file=sys.stderr)
    for phase, track in all_tracks:
        if reason and track["videoId"] in misses:
            track["audio"] = None
            continue
        feats, err = source.get(track["videoId"], f"{track['artist']} - {track['title']}", track.get("duration_seconds"))
        track["audio"] = feats
        if err:
            issues.append(f"[{phase['name']}] audio unanalyzed ({err}): {_label(track)}")

    if audio_queue.added_count():
        print(f"Queued {audio_queue.added_count()} track(s) for full analysis at home "
              "(save the data repo so it gets there).", file=sys.stderr)

    last_track = all_tracks[-1][1]
    voice_frac = audio_policy.get("voice_flag_frac")
    if voice_frac is not None:
        for phase, track in all_tracks:
            feats = track["audio"]
            verdict = voice_verdict(track["videoId"], f"{track['artist']} - {track['title']}",
                                    track["duration_seconds"])
            if (track.get("query") in vocal_ok_queries or track["videoId"] in vocal_ok_queries or verdict == "ok"
                    or _in_vocal_exception_slot(track, last_track, vocal_policy)):
                continue
            url = f"https://www.youtube.com/watch?v={track['videoId']}"
            if verdict == "salient":
                issues.append(f"[{phase['name']}] voice (you marked it salient): {_label(track)} {url}")
            elif feats and feats["voice_frac"] >= voice_frac:
                segs = feats.get("voice_segments") or []
                when = ", ".join(f"{format_mmss(x)}-{format_mmss(y)}" for x, y in segs[:4]) + (" ..." if len(segs) > 4 else "")
                where = f" at {when}" if segs else ""
                share = "of the 30 s preview" if is_preview(feats) else f"of track{where}"
                issues.append(f"[{phase['name']}] possible voice in audio ({feats['voice_frac']:.0%} {share}; "
                              f"listen, then record with analyze_tracks.py --mark-voice): {_label(track)} "
                              f"{url}&t={segs[0][0] if segs else 0}s")

    max_loud = audio_policy.get("max_loudness_rise_lu")
    max_arousal = audio_policy.get("max_arousal_jump")
    max_tempo = audio_policy.get("max_tempo_ratio")
    for (pa, a), (pb, b) in zip(all_tracks, all_tracks[1:]):
        if not a["audio"] or not b["audio"]:
            continue
        t = transition(a["audio"], b["audio"], audio_policy.get("playback_normalization_lufs"),
                       audio_policy.get("min_bpm_confidence") or 0)
        where = pb["name"] if pa is pb else f"{pa['name']}->{pb['name']}"
        pair = f"at {format_mmss(b['start_seconds'])}: {a['artist']} - {a['title']!r} -> {_label(b, at=False)}"
        if max_loud is not None and t["loudness_rise_lu"] is not None and t["loudness_rise_lu"] > max_loud:
            issues.append(f"[{where}] opens {t['loudness_rise_lu']:+.1f} LU louder than the previous track {pair}")
        if max_arousal is not None and abs(t["arousal_delta"]) > max_arousal:
            note = " (preview: approximate; edges not checked)" if t["preview"] else ""
            issues.append(f"[{where}] energy jump (arousal {t['arousal_delta']:+.1f}){note} {pair}")
        if max_tempo is not None and t["tempo_ratio"] is not None and t["tempo_ratio"] > max_tempo:
            issues.append(f"[{where}] tempo jump (x{t['tempo_ratio']:.2f}) {pair}")

    issues.extend(_arc_issues(resolved_phases, segment_configs, audio_policy))


def _arc_issues(resolved_phases: list[dict], segment_configs: dict[str, dict],
                audio_policy: dict) -> list[str]:
    """Advisories for segments whose intensity arc runs against their
    configured "arc": any single step against it beyond arc_tolerance, and an
    overall rank trend below arc_min_correlation. Tracks whose top styles
    match audio_policy["arc_exclude_styles"] (e.g. field recordings, whose
    arousal score is noise) are left out of both checks."""
    issues: list[str] = []
    metric = audio_policy.get("arc_metric") or "arousal"
    tolerance = audio_policy.get("arc_tolerance") or 0
    min_corr = audio_policy.get("arc_min_correlation")
    exclude = [s.casefold() for s in audio_policy.get("arc_exclude_styles") or []]
    for phase in resolved_phases:
        arc = (segment_configs.get(phase["name"]) or {}).get("arc")
        if arc not in ("rising", "falling"):
            continue
        tracks = [t for t in phase["tracks"] if t.get("audio") and t["audio"].get(metric) is not None]
        skipped = [t for t in tracks if _arc_excluded(t["audio"], exclude)]
        if skipped:
            issues.append(f"[{phase['name']}] arc check skips {', '.join(exclude)} track(s): "
                          + ", ".join(_label(t) for t in skipped))
            tracks = [t for t in tracks if t not in skipped]
        if len(tracks) < 2:
            continue
        sign = 1 if arc == "rising" else -1
        for a, b in zip(tracks, tracks[1:]):
            step = (b["audio"][metric] - a["audio"][metric]) * sign
            if step < -tolerance:
                issues.append(
                    f"[{phase['name']}] arc should be {arc}, but {metric} goes {a['audio'][metric]:.1f} -> "
                    f"{b['audio'][metric]:.1f} at {format_mmss(b['start_seconds'])}: "
                    f"{a['artist']} - {a['title']!r} -> {_label(b, at=False)}")
        values = [t["audio"][metric] for t in tracks]
        corr = _rank_correlation(values) * sign
        if min_corr is not None and len(values) >= 3 and corr < min_corr:
            issues.append(f"[{phase['name']}] arc should be {arc} overall, but {metric} barely follows it "
                          f"(trend {corr:+.2f} < {min_corr}): {', '.join(f'{v:.1f}' for v in values)}")
    return issues


# The timeline shows a track's top two styles; arc exclusion looks at the same.
ARC_EXCLUDE_TOP_STYLES = 2


def _arc_excluded(feats: dict, exclude: list[str]) -> bool:
    styles = [name.casefold() for name, _ in (feats.get("styles") or [])[:ARC_EXCLUDE_TOP_STYLES]]
    return any(e in name for e in exclude for name in styles)


def _rank_correlation(values: list[float]) -> float:
    """Spearman correlation of values against their order (+1 = steadily
    rising, -1 = steadily falling). Tolerates the dips a gradual arc has."""
    n = len(values)
    if n < 2:
        return 0.0
    order = sorted(range(n), key=lambda i: values[i])
    ranks = [0] * n
    for rank, i in enumerate(order):
        ranks[i] = rank
    mean = (n - 1) / 2
    cov = sum((i - mean) * (r - mean) for i, r in enumerate(ranks))
    var = sum((i - mean) ** 2 for i in range(n))
    return cov / var


def _cached(video_id: str) -> bool:
    from audio import cached_features

    return cached_features(video_id) is not None


def _label(track: dict, at: bool = True) -> str:
    label = f"{track['artist']} - {track['title']!r}"
    return f"{label} at {format_mmss(track['start_seconds'])}" if at else label


def _where_used(track: dict, entry: dict) -> str:
    """Say which used track a match came from, when it isn't obvious."""
    other = "" if entry["videoId"] == track["videoId"] else f"same recording as {entry['label']!r} "
    return f" ({other}{'on' if entry['source'] == 'track exclude-list' else 'in'} {entry['source']})"


def _resolved_name(track: dict) -> str:
    return f"{', '.join(track.get('artists') or [track['artist']])} - {track['title']!r}"


def _add_match_issues(phase: str, entry: dict, track: dict, issues: list[str]) -> None:
    """Report how well the resolved track matches what the plan asked for.

    A mismatch is blocking: the fix is a better query or hints, or pinning
    the intended track's videoId (which is also how to accept a mismatch on
    purpose). Close matches and notes are advisory."""
    match = track["match"]
    label = entry_label(entry)
    got = f"{_resolved_name(track)} [{format_mmss(track['duration_seconds'])}, {track['videoId']}]"
    if match["status"] == "mismatch":
        alts = [a for a in track.get("alternatives") or [] if a["status"] != "mismatch"]
        hint = ("; better candidates: " + ", ".join(f"{a['artist']} - {a['title']!r} {a['videoId']}" for a in alts)) if alts else ""
        issues.append(f"[{phase}] MISMATCH: {label!r} resolved to {got}: {'; '.join(match['problems'])}{hint}. "
                      f"Fix the query, or pin the intended videoId (search_tracks.py -n 5 --deep) "
                      f'-- {{"query": {json.dumps(label, ensure_ascii=False)}, "videoId": "..."}} -- to accept a track explicitly')
    elif match["status"] == "close":
        issues.append(f"[{phase}] approximate match (check it): {label!r} -> {got}")
    elif match.get("query_status") == "mismatch":
        # Advisory, since pinning is how to accept a mismatch on purpose; but
        # with dry-runs pinning automatically, the likelier cause is a query
        # edited while its old videoId stayed.
        problems = "; ".join(n.removeprefix("pinned despite: ") for n in match["notes"])
        issues.append(f"[{phase}] PINNED TRACK DOESN'T MATCH ITS QUERY (did you change the query and keep "
                      f"the old videoId? Delete the videoId to re-resolve): {label!r} -> {got}: {problems}")
        return
    for note in match["notes"]:
        issues.append(f"[{phase}] resolution note: {label!r} -> {got}: {note}")


def pin_plan(plan_path: str, plan: dict, resolved_phases: list[dict],
             statuses: tuple[str, ...] = ("ok", "close")) -> int:
    """Rewrite plan_path so every query entry whose match status is in
    statuses becomes {"query", "videoId"}, making later runs and syncs
    resolve to exactly the same tracks. Mismatches and already-pinned entries
    (including bare videoIds) are left alone. Returns the number pinned."""
    phases = plan.get("phases") or plan.get("segments") or []
    pinned = 0
    for phase in resolved_phases:
        for track in phase["tracks"]:
            if track["match"]["status"] not in statuses or "plan_ref" not in track:
                continue
            p, i = track["plan_ref"]
            entry = phases[p]["tracks"][i]
            obj = {"query": entry} if isinstance(entry, str) else dict(entry)
            if obj.get("videoId"):
                continue
            obj["videoId"] = track["videoId"]
            phases[p]["tracks"][i] = obj
            pinned += 1
    if pinned:
        Path(plan_path).write_text(dump_plan(plan))
    return pinned


def dump_plan(plan: dict) -> str:
    """JSON with each object track entry kept on one line, for hand editing."""
    text = json.dumps(plan, indent=2, ensure_ascii=False)
    text = re.sub(r'\{\n\s+("query"[^{}\[\]]*?)\n\s+\}',
                  lambda m: "{" + re.sub(r",\n\s+", ", ", m.group(1)) + "}", text)
    return text + "\n"


def build_timeline(
    client,
    plan: dict,
    protocol: dict,
    exclude_dir: str | None = None,
    check_lyrics: bool = True,
    used: UsedTracks | None = None,
    check_audio: bool = True,
) -> tuple[list[dict], list[str]]:
    """Resolve every track in the plan against a protocol. Returns
    (resolved_phases, issues).

    Each track gets a cumulative "start_seconds" (its position from the top
    of the playlist, not just its own duration). If the protocol sets
    total_target_seconds, that doubles as the grand-total minimum and the
    hard "no track may start at/after this" boundary; content past it is
    otherwise unconstrained.

    used defaults to every excluded playlist/track under exclude_dir, fetched
    live, or nothing if exclude_dir is None (no-reuse tracking is opt-in).
    Pass it explicitly (e.g. with a playlist's own tracks taken out) when
    validating an edit to a playlist that is itself already excluded, as
    --sync does. Tracks match by videoId or by recording (ytm.UsedTracks), so
    another upload of a used track is caught too.
    """
    if used is None:
        used = get_used_tracks(client, exclude_dir) if exclude_dir else UsedTracks()
    in_plan = UsedTracks()
    segments = protocol.get("segments") or []
    has_fixed_segments = bool(segments)
    segment_configs = {s["name"]: s for s in segments}
    total_target = protocol.get("total_target_seconds")
    tolerance = protocol.get("phase_tolerance_seconds") or 0
    diversity = protocol.get("diversity")

    resolved_phases = []
    issues: list[str] = []
    artist_counts: dict[str, int] = {}
    cumulative = 0

    plan_phases = plan.get("phases") or plan.get("segments") or []
    entries = [e for p in plan_phases for e in p.get("tracks", [])]
    lookups = lookup_videos(client, pinned_ids(entries))
    # Searches stay one at a time: they share the catalog cache file.
    searched = progress("searched for unpinned tracks", len(entries) - len(pinned_ids(entries)))
    for phase_index, phase_plan in enumerate(plan_phases):
        name = phase_plan["name"]
        seg_cfg = segment_configs.get(name)
        if has_fixed_segments and seg_cfg is None:
            issues.append(f"unknown phase name {name!r}; expected one of {list(segment_configs)}")
        target = phase_plan.get("target_seconds", (seg_cfg or {}).get("target_seconds"))
        diversity_exempt = bool((seg_cfg or {}).get("diversity_exempt"))
        count_to_boundary_only = bool((seg_cfg or {}).get("count_to_boundary_only"))
        phase_start = cumulative

        resolved_tracks = []
        prev_artist = None
        for index, raw_entry in enumerate(phase_plan.get("tracks", [])):
            try:
                entry = normalize_entry(raw_entry)
            except ValueError as exc:
                issues.append(f"[{name}] INVALID ENTRY: {exc}")
                continue
            track = resolve_entry(client, entry, lookups)
            if not entry["videoId"]:
                searched()
            if track is None:
                pinned = f" (pinned videoId {entry['videoId']})" if entry["videoId"] else ""
                hint = (f'; if this is a query, write it as {{"query": {json.dumps(raw_entry)}}}'
                        if isinstance(raw_entry, str) and entry["videoId"] else "")
                issues.append(f"[{name}] NOT FOUND{pinned}: {entry_label(entry)!r}{hint}")
                continue
            track["plan_ref"] = (phase_index, index)
            _add_match_issues(name, entry, track, issues)
            identity = (track["videoId"], track["artist"], track["title"], track["duration_seconds"])
            hit = used.match(*identity)
            if hit and hit[0] == "same":
                issues.append(f"[{name}] ALREADY USED (skipped): {_label(track, at=False)}{_where_used(track, hit[1])}")
                continue
            if hit and hit[1]["source"] == "track exclude-list":
                issues.append(
                    f"[{name}] other version of a banned track {hit[1]['label']!r} (listen; it may be "
                    f"quite different, or ban it too with --add-exclude-track): {_label(track, at=False)}")
            elif hit:
                issues.append(
                    f"[{name}] possible other version of a used track (length {format_mmss(track['duration_seconds'])} "
                    f"vs {format_mmss(hit[1]['duration_seconds'])}; listen): {_label(track, at=False)}"
                    f"{_where_used(track, hit[1])}")
            dup = in_plan.match(*identity)
            if dup and dup[0] == "same":
                issues.append(f"[{name}] DUPLICATE in plan (skipped): {_label(track, at=False)} "
                              f"(same recording as {dup[1]['label']!r} in {dup[1]['source']})")
                continue
            in_plan.add_track(track, source=name)

            artist = track["artist"]
            if diversity and not diversity_exempt:
                max_per_artist = diversity.get("max_tracks_per_artist")
                no_consecutive = diversity.get("no_consecutive_same_artist", True)
                if no_consecutive and artist == prev_artist:
                    issues.append(f"[{name}] consecutive same-artist tracks: {artist!r}")
                artist_counts[artist] = artist_counts.get(artist, 0) + 1
                if max_per_artist and artist_counts[artist] == max_per_artist + 1:
                    issues.append(f"artist {artist!r} exceeds cap of {max_per_artist} tracks/playlist")
            prev_artist = artist

            if total_target is not None and cumulative >= total_target:
                issues.append(
                    f"[{name}] STARTS AT/AFTER BOUNDARY: {track['artist']} - {track['title']!r} "
                    f"starts at {format_mmss(cumulative)} (boundary {format_mmss(total_target)})"
                )

            track["start_seconds"] = cumulative
            resolved_tracks.append(track)
            cumulative += track["duration_seconds"] or 0

        phase_total = sum(t["duration_seconds"] or 0 for t in resolved_tracks)

        if target is not None:
            if count_to_boundary_only and total_target is not None:
                # Content past the boundary is irrelevant to length (e.g. a
                # clinician fades the music out around then regardless of
                # what's queued), so only count the portion of this segment
                # that falls before the boundary -- and only flag a
                # shortfall, never an overflow.
                effective_total = max(0, min(phase_total, total_target - phase_start))
                if effective_total < target - tolerance:
                    issues.append(
                        f"[{name}] duration {format_mmss(effective_total)} (before {format_mmss(total_target)}) "
                        f"is under target {format_mmss(target)} by more than {tolerance}s"
                    )
            elif abs(phase_total - target) > tolerance:
                issues.append(
                    f"[{name}] duration {format_mmss(phase_total)} is off target "
                    f"{format_mmss(target)} by more than {tolerance}s"
                )

        resolved_phases.append({
            "name": name,
            "target_seconds": target,
            "tracks": resolved_tracks,
            "total_seconds": phase_total,
            "start_seconds": phase_start,
        })

    grand_total = cumulative
    if total_target is not None and grand_total < total_target:
        issues.append(
            f"TOTAL {format_mmss(grand_total)} is under the {format_mmss(total_target)} minimum"
        )

    vocal_ok_queries = set(plan.get("vocal_ok", []))
    _apply_vocal_checks(client, resolved_phases, issues, check_lyrics, vocal_ok_queries, protocol["vocal_policy"])
    if check_audio and protocol.get("audio_policy"):
        _apply_audio_checks(resolved_phases, issues, segment_configs, vocal_ok_queries,
                            protocol["vocal_policy"], protocol["audio_policy"])

    return resolved_phases, issues


MATCH_MARKS = {"mismatch": "  <-- MISMATCH", "close": "  (~ approximate)", "pinned": "  (pinned)"}


def print_timeline(resolved_phases: list[dict], issues: list[str]) -> None:
    show_audio = any("audio" in t for p in resolved_phases for t in p["tracks"])
    if show_audio:
        from audio import summary_columns
    print(f"{'Time':>8}  {'Phase':<10} " + (f"{'Audio (see analyze_tracks.py --help)':<67} " if show_audio else "") + "Track")
    rule = "-" * (138 if show_audio else 70)
    print(rule)
    total = 0
    for phase in resolved_phases:
        target_str = format_mmss(phase["target_seconds"]) if phase["target_seconds"] is not None else "n/a"
        print(f"{'':>8}  {'--- ' + phase['name'] + ' ---':<10}"
              f" (target {target_str}, actual {format_mmss(phase['total_seconds'])})")
        for track in phase["tracks"]:
            audio_cols = summary_columns(track.get("audio")) + " " if show_audio else ""
            mark = MATCH_MARKS.get(track.get("match", {}).get("status"), "")
            print(f"{format_mmss(track['start_seconds']):>8}  {phase['name']:<10} {audio_cols}{track['artist']} - {track['title']}"
                  f"  [{format_mmss(track['duration_seconds'])}]  {track['videoId']}{mark}")
            total = track["start_seconds"] + (track["duration_seconds"] or 0)
    print(rule)
    print(f"{format_mmss(total):>8}  TOTAL")

    if issues:
        print(f"\n{len(issues)} issue(s):")
        for issue in issues:
            print(f"  - {issue}")
    else:
        print("\nNo issues.")


def _report_pins(plan_path: str, plan: dict, resolved_phases: list[dict], dry_run: bool) -> None:
    """Pin resolved tracks into the plan file. A dry-run pins only verified
    ("ok") matches, so the live run uses exactly the tracks it checked; an
    approximate match waits for a person to check it. A create or sync also
    pins approximate matches, which the user approved by running it, and does
    so before its first write, so a run that stops partway resumes with them."""
    statuses = ("ok",) if dry_run else ("ok", "close")
    n = pin_plan(plan_path, plan, resolved_phases, statuses)
    if n:
        print(f"\nPinned {n} track(s) in {plan_path} (as {{\"query\", \"videoId\"}}), "
              "so later runs and syncs resolve to exactly these tracks.")
    unpinned = [t for p in resolved_phases for t in p["tracks"]
                if t["match"]["status"] == "close" and "close" not in statuses]
    if unpinned:
        print(f"{len(unpinned)} approximate match(es) left unpinned: check them, then pin the right "
              "videoId in the plan (or fix the query).")


def cmd_plan(client, plan_path: str, protocol: dict, exclude_dir: str | None, dry_run: bool, check_lyrics: bool = True, check_audio: bool = True, pin: bool = True, writer_factory=None) -> int:
    plan = json.loads(Path(plan_path).read_text())
    resolved_phases, issues = build_timeline(client, plan, protocol, exclude_dir=exclude_dir, check_lyrics=check_lyrics, check_audio=check_audio)
    print_timeline(resolved_phases, issues)
    if pin and dry_run:
        _report_pins(plan_path, plan, resolved_phases, dry_run=True)

    blocking = blocking_issues(issues)
    if blocking:
        print("\nBlocking issues present (missing/mismatched/reused/vocal tracks, timing violations). "
              "Revise the plan and re-run before creating." if not dry_run else
              "\n(Dry run only shown above; resolve blocking issues before a live create.)")
        if not dry_run:
            return 1

    if dry_run:
        units = _create_units(sum(len(phase["tracks"]) for phase in resolved_phases))
        print("\nA live create would use no Data API units (YTM_WRITER=browser)." if _browser_writer() else
              f"\nA live create would use ~{quota_note(units)} Data API units.")
        if note := _multi_day_note(units):
            print(note)
        print("\nDry run only -- nothing was created.")
        return 0

    title_prefix = protocol.get("title_prefix") or "YouTube Music Playlist"
    title = plan.get("title") or f"{title_prefix} — {date.today().isoformat()}"
    all_video_ids = [t["videoId"] for phase in resolved_phases for t in phase["tracks"]]

    writer = _make_writer(writer_factory)
    if pin:
        _report_pins(plan_path, plan, resolved_phases, dry_run=False)
    _warn_if_costly(writer, _create_units(len(all_video_ids)))
    playlist_id = writer.create(
        title,
        protocol.get("description") or "Generated by yt-music-playlist skill.",
        protocol.get("privacy_status") or "UNLISTED",
    )
    # Before adding tracks, so a failure partway doesn't hide the new playlist.
    print(f"\nCreated playlist: {title}")
    print(f"URL: https://music.youtube.com/playlist?list={playlist_id}", flush=True)
    try:
        writer.add_all(playlist_id, all_video_ids)
        _verify_order(writer, playlist_id, all_video_ids)
    except Exception:
        print(f"The playlist was created but is incomplete. Don't create it again: once the error below is "
              f"fixed (or the quota has reset), finish it with --sync {playlist_id} --plan {plan_path}", file=sys.stderr)
        raise
    print(f"({len(all_video_ids)} tracks added.)")
    _report_units(writer)
    print("\nListen to it, then if you want to edit it:")
    print(f"  python3 build_playlist.py --show {playlist_id}")
    if exclude_dir:
        print(f"  python3 build_playlist.py --exclude-dir {exclude_dir} --sync {playlist_id} --plan {plan_path} --dry-run   # after editing the plan")
        print(
            "\nNOT yet finalized -- its tracks can still be reused elsewhere and it "
            "won't be protected from a future --sync overwrite by name collision:"
        )
        print(f"  python3 build_playlist.py --exclude-dir {exclude_dir} --finalize {playlist_id}   # once you confirm it's done")
    else:
        print(f"  python3 build_playlist.py --sync {playlist_id} --plan {plan_path} --dry-run   # after editing the plan")
    return 0


def cmd_show(client, playlist_id: str) -> int:
    playlist = client.get_playlist(playlist_id, limit=None)
    print(f"Title: {playlist.get('title')}")
    print(f"{'Time':>8}  Track")
    print("-" * 90)
    cumulative = 0
    for track in playlist.get("tracks", []):
        artists = track.get("artists") or []
        artist = artists[0]["name"] if artists else "Unknown"
        duration = track.get("duration_seconds") or 0
        unavailable = "  UNAVAILABLE" if track.get("isAvailable") is False else ""
        print(
            f"{format_mmss(cumulative):>8}  {artist} - {track.get('title')}  [{format_mmss(duration)}]{unavailable}"
            f"  videoId={track.get('videoId')}"
        )
        cumulative += duration
    print("-" * 90)
    print(f"{format_mmss(cumulative):>8}  TOTAL")
    return 0


def cmd_sync(client, playlist_id: str, plan_path: str, protocol: dict, exclude_dir: str | None, dry_run: bool, check_lyrics: bool = True, check_audio: bool = True, pin: bool = True, writer_factory=None, full_replace: bool = False) -> int:
    plan = json.loads(Path(plan_path).read_text())
    current = client.get_playlist(playlist_id, limit=None)
    current_tracks = current.get("tracks", [])
    own_ids = {t["videoId"] for t in current_tracks if t.get("videoId")}
    used = get_used_tracks(client, exclude_dir).without(own_ids) if exclude_dir else UsedTracks()

    resolved_phases, issues = build_timeline(client, plan, protocol, exclude_dir=exclude_dir, check_lyrics=check_lyrics, used=used, check_audio=check_audio)
    print_timeline(resolved_phases, issues)
    if pin and dry_run:
        _report_pins(plan_path, plan, resolved_phases, dry_run=True)

    blocking = blocking_issues(issues)
    if blocking:
        print("\nBlocking issues present. Revise the plan and re-run before syncing." if not dry_run else
              "\n(Dry run only shown above; resolve blocking issues before a live sync.)")
        if not dry_run:
            return 1

    target = [t["videoId"] for phase in resolved_phases for t in phase["tracks"]]
    names = {t["videoId"]: _track_name(t) for t in current_tracks if t.get("videoId")}
    names.update({t["videoId"]: f"{t['artist']} - {t['title']}" for p in resolved_phases for t in p["tracks"]})

    if dry_run:
        current_items = [{"item_id": None, "videoId": t["videoId"]} for t in current_tracks if t.get("videoId")]
        _print_sync_ops(current_items, target, names, full_replace)
        print(f"\nDry run only -- {playlist_id} was not modified.")
        return 0

    writer = _make_writer(writer_factory)
    if pin:
        _report_pins(plan_path, plan, resolved_phases, dry_run=False)
    current_items = writer.list_items(playlist_id)
    if full_replace or not writer.diff_sync:
        _warn_if_costly(writer, UNIT_COSTS["delete"] * len(current_items) + UNIT_COSTS["insert"] * len(target))
        # Adds first, so a failed one leaves the old tracks in place.
        writer.add_all(playlist_id, target)
        writer.delete_all(playlist_id, current_items)
        summary = f"replaced {len(current_items)} track(s) with {len(target)} from the plan"
    else:
        ops = plan_sync_ops(current_items, target)
        _warn_if_costly(writer, estimate_units(ops))
        try:
            apply_ops(writer, playlist_id, ops)
        except QuotaExceeded:
            print("The sync is incomplete, but the edits made so far are kept. Run the same command again once "
                  "the quota has reset, and it will make the rest.", file=sys.stderr)
            raise
        summary = f"applied {len(ops)} edit(s)" if ops else "already matched the plan"
    _verify_order(writer, playlist_id, target)

    print(f"\nSynced {playlist_id}: {summary}.")
    _report_units(writer)
    if exclude_dir:
        print("Still not finalized -- run --finalize once you confirm it's done.")
    return 0


# A sync lists the playlist once to plan and at least once to verify.
SYNC_LISTS = 2


def _print_sync_ops(current_items: list[dict], target: list[str], names: dict[str, str],
                    full_replace: bool) -> None:
    """What a live sync would do, and its Data API cost."""
    if not full_replace and _browser_writer():
        print("\n(YTM_WRITER=browser: a live sync adds every track again, then removes the old ones; what follows is "
              "what the Data API writer would do. The browser writer uses no Data API units.)")
    if full_replace:
        units = UNIT_COSTS["delete"] * len(current_items) + UNIT_COSTS["insert"] * len(target) + SYNC_LISTS * UNIT_COSTS["list"]
        print(f"\nA live --full-replace sync would remove {len(current_items)} and add {len(target)} "
              f"track(s): ~{quota_note(units)} Data API units.")
        return
    ops = plan_sync_ops(current_items, target)
    if not ops:
        print("\nThe live playlist already matches the plan: a sync would change nothing.")
        return
    units = estimate_units(ops, lists=SYNC_LISTS)
    print(f"\nA live sync would apply {len(ops)} edit(s), ~{quota_note(units)} Data API units:")
    for op in ops:
        print(f"  {describe(op, names)}")
    if note := _multi_day_note(units):
        print(note)


def _unavailable_tracks(playlist: dict) -> list[dict]:
    """Tracks YouTube Music marks unplayable (removed, region-blocked, etc.)."""
    return [t for t in playlist.get("tracks", []) if t.get("isAvailable") is False]


def _track_name(track: dict) -> str:
    artists = track.get("artists") or []
    return f"{artists[0]['name'] if artists else 'Unknown'} - {track.get('title')}"


def _read_playlist(client, playlist_id: str) -> dict | None:
    try:
        return client.get_playlist(playlist_id, limit=None)
    except Exception as exc:  # noqa: BLE001 - one bad id shouldn't abort the rest
        print(f"  warning: could not fetch playlist {playlist_id!r}: {exc}", file=sys.stderr)
        return None


def default_availability_targets(protocol: dict, exclude_dir: str | None) -> tuple[list[str], list[str]]:
    """(candidate pool ids, finished playlist ids) a protocol cares about:
    candidate_pools() and, with no-reuse tracking on, the exclude-list's
    finished playlists."""
    pools = [p["id"] for p in candidate_pools(protocol, exclude_dir)]
    finished = [e["id"] for e in load_exclude_list(exclude_dir)] if exclude_dir else []
    return pools, [f for f in finished if f not in pools]


def cmd_check_availability(client, pool_ids: list[str], other_ids: list[str]) -> int:
    """Report unavailable tracks. Candidate pools are prune targets;
    anything else (e.g. a finished session) needs its tracks replaced."""
    found = unreadable = 0
    for pid, is_pool in [(p, True) for p in pool_ids] + [(p, False) for p in other_ids]:
        playlist = _read_playlist(client, pid)
        if playlist is None:
            unreadable += 1
            continue
        bad = _unavailable_tracks(playlist)
        found += len(bad)
        if not bad:
            continue
        kind = "candidate pool -- prune with --prune-unavailable" if is_pool else "needs replacement"
        print(f"{playlist.get('title')} ({pid}) [{kind}]:")
        for t in bad:
            print(f"  UNAVAILABLE: {_track_name(t)}  videoId={t.get('videoId')}")
    print(f"{found} unavailable track(s) across {len(pool_ids) + len(other_ids)} playlist(s)."
          + (f" {unreadable} couldn't be read." if unreadable else ""))
    return 2 if unreadable else 0


def cmd_prune_unavailable(client, playlist_ids: list[str], dry_run: bool, writer_factory=None) -> int:
    """Availability comes from the (unauthenticated) reader; removing needs
    each item's id, which only the writer can list."""
    writer = None if dry_run else _make_writer(writer_factory)
    removed = unreadable = 0
    for pid in playlist_ids:
        playlist = _read_playlist(client, pid)
        if playlist is None:
            unreadable += 1
            continue
        bad = [t for t in _unavailable_tracks(playlist) if t.get("videoId")]
        for t in bad:
            print(f"{'would remove' if dry_run else 'removing'} from {playlist.get('title')!r}: {_track_name(t)}")
        if bad and not dry_run:
            bad_ids = {t["videoId"] for t in bad}
            writer.delete_all(pid, [i for i in writer.list_items(pid) if i["videoId"] in bad_ids])
            print("  (removals can take several seconds to show up in a re-read of the playlist)")
        removed += len(bad)
    print(f"{removed} unavailable track(s) {'to remove' if dry_run else 'removed'} across {len(playlist_ids)} playlist(s).")
    if writer is not None:
        _report_units(writer)
    return 2 if unreadable else 0


def cmd_finalize(client, exclude_dir: str, playlist_id: str, pool_ids: set[str] = frozenset()) -> int:
    if _refuse_pools([playlist_id], pool_ids):
        return 2
    playlist = client.get_playlist(playlist_id, limit=1)
    name = playlist.get("title", playlist_id)
    add_to_exclude_list(exclude_dir, playlist_id, name)
    print(f"Finalized: {playlist_id} ({name!r}) -- its tracks won't be reused in future playlists.")
    return 0


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):  # show output as it comes, even when redirected to a file
        sys.stdout.reconfigure(line_buffering=True)
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--list-playlists", action="store_true", help="list library playlists as JSON, then exit")
    parser.add_argument("--add-exclude", nargs="+", metavar="PLAYLIST_ID", help="finalize playlist id(s) by adding them to the exclude-list, then exit")
    parser.add_argument("--remove-exclude", nargs="+", metavar="PLAYLIST_ID", help="remove playlist id(s) from the exclude-list, then exit")
    parser.add_argument("--list-pools", action="store_true", help="list the candidate pools (playlists to draw tracks from) with their notes, then exit")
    parser.add_argument("--add-pool", nargs="+", metavar="PLAYLIST_ID", help="save playlist id(s) as candidate pools beside the exclude lists, then exit; repeat it to refresh a pool's name or note")
    parser.add_argument("--note", help="with --add-pool: what's in the pool and how to use it")
    parser.add_argument("--remove-pool", nargs="+", metavar="PLAYLIST_ID", help="forget candidate pool(s), then exit; the playlists themselves aren't changed")
    parser.add_argument("--add-exclude-track", nargs="+", metavar="TRACK", help='resolve and permanently exclude track(s): "Artist - Title" queries or videoIds')
    parser.add_argument("--list-exclude-tracks", action="store_true", help="print the permanent track exclude-list, then exit")
    parser.add_argument("--exclude-dir", metavar="DIR", help="directory holding this consumer's exclude-playlists.json / exclude-tracks.json; overrides a --protocol's own \"exclude_dir\" if both are given")
    parser.add_argument("--protocol", metavar="PROTOCOL_JSON", help="path to a protocol config (segments, timing, diversity, vocal policy); omit for an unconstrained playlist")
    parser.add_argument("--plan", metavar="PLAN_JSON", help="path to a curated track plan (see module docstring)")
    parser.add_argument("--dry-run", action="store_true", help="resolve and print the timeline, but create/sync nothing")
    parser.add_argument("--no-lyrics-check", action="store_true", help="skip network lyrics lookups (title heuristic still runs); use for fast timing-only iteration")
    parser.add_argument("--no-audio-check", action="store_true", help="skip a protocol's audio_policy analysis (audio columns and advisories); use for fast iteration")
    parser.add_argument("--no-pin", action="store_true", help="don't write resolved videoIds back into the plan file (by default a dry-run pins verified tracks, and a create/sync pins every track it used)")
    parser.add_argument("--pin", action="store_true", help=argparse.SUPPRESS)  # the default now; kept so old commands work
    parser.add_argument("--show", metavar="PLAYLIST_ID", help="print a live playlist's current timeline (with videoIds), then exit")
    parser.add_argument("--sync", metavar="PLAYLIST_ID", help="reconcile a live, not-yet-finalized playlist to --plan with the fewest edits (a dry-run lists them and their quota cost)")
    parser.add_argument("--full-replace", action="store_true", help="with --sync: add all the plan's tracks, then remove the old ones (the old algorithm; costs ~50 Data API units per track removed and added)")
    parser.add_argument("--check-availability", nargs="*", metavar="PLAYLIST_ID", help="report tracks YouTube Music marks unavailable; with no ids, checks the candidate pools plus the exclude-list's finished playlists")
    parser.add_argument("--prune-unavailable", nargs="*", metavar="PLAYLIST_ID", help="remove unavailable tracks (honors --dry-run); with no ids, prunes the candidate pools only")
    parser.add_argument("--finalize", metavar="PLAYLIST_ID", help="record a playlist's tracks as used so they won't be reused in future runs, then exit")
    args = parse_args_with_video_ids(parser)

    checking = args.check_availability is not None
    pruning = args.prune_unavailable is not None
    if not any([
        args.list_playlists, args.add_exclude, args.remove_exclude, args.add_exclude_track,
        args.list_exclude_tracks, args.plan, args.show, args.sync, args.finalize, checking, pruning,
        args.list_pools, args.add_pool, args.remove_pool,
    ]):
        parser.error(
            "one of --list-playlists, --add-exclude, --remove-exclude, --add-exclude-track, "
            "--list-exclude-tracks, --plan, --show, --sync, --finalize, --check-availability, "
            "--prune-unavailable, --list-pools, --add-pool, or --remove-pool is required"
        )
    if args.sync and not args.plan:
        parser.error("--sync requires --plan")
    if args.note and not args.add_pool:
        parser.error("--note goes with --add-pool")

    try:
        for name in ("add_exclude", "remove_exclude", "check_availability", "prune_unavailable", "add_pool", "remove_pool"):
            if getattr(args, name):
                setattr(args, name, [parse_playlist_id(p) for p in getattr(args, name)])
        for name in ("finalize", "sync", "show"):
            if getattr(args, name):
                setattr(args, name, parse_playlist_id(getattr(args, name)))
    except ValueError as exc:
        parser.error(str(exc))

    protocol = load_protocol(args.protocol)
    exclude_dir, exclude_source = resolve_exclude_dir(args.exclude_dir, protocol, args.protocol)
    if exclude_dir and (args.plan or args.list_exclude_tracks or args.list_pools):
        print(f"exclude lists: {exclude_dir} ({exclude_source})", file=sys.stderr)

    # In the cloud, a protocol's legacy exclude_dir is an empty per-machine
    # path: a live write would silently reuse tracks, and an exclude-list
    # edit would be lost with the VM.
    if in_cloud() and ytm.data_root() is None and exclude_source == "legacy":
        writes = (args.plan and not args.dry_run) or any([
            args.add_exclude, args.remove_exclude, args.add_exclude_track, args.finalize,
            args.add_pool, args.remove_pool])
        if writes:
            print(f"Refusing: {CLOUD_NO_DATA_ROOT}. Start the session with both repositories, or set "
                  "YTM_DATA_ROOT; see references/cloud.md. Dry-runs still work.", file=sys.stderr)
            return 2
        if args.plan:
            print(f"WARNING: {CLOUD_NO_DATA_ROOT}: this dry-run can't catch reused tracks.", file=sys.stderr)

    needs_exclude_dir = any([
        args.add_exclude, args.remove_exclude, args.add_exclude_track, args.list_exclude_tracks,
        args.finalize, args.add_pool, args.remove_pool,
    ])
    if needs_exclude_dir and not exclude_dir:
        parser.error("no exclude-dir available for this command -- pass --exclude-dir, or use --protocol pointing at a config with its own \"exclude_dir\"")

    # Every read is unauthenticated; commands that write build the writer
    # themselves, only when they're about to write.
    client = get_reader()
    pool_ids = {p["id"] for p in candidate_pools(protocol, exclude_dir)}

    if args.list_playlists:
        return cmd_list_playlists()
    if args.add_exclude:
        return cmd_add_exclude(client, exclude_dir, args.add_exclude, pool_ids)
    if args.list_pools:
        return cmd_list_pools(candidate_pools(protocol, exclude_dir))
    if args.add_pool:
        return cmd_add_pool(client, exclude_dir, args.add_pool, args.note)
    if args.remove_pool:
        return cmd_remove_pool(exclude_dir, protocol, args.remove_pool)
    if args.remove_exclude:
        return cmd_remove_exclude(exclude_dir, args.remove_exclude)
    if args.add_exclude_track:
        return cmd_add_exclude_track(client, exclude_dir, args.add_exclude_track)
    if args.list_exclude_tracks:
        return cmd_list_exclude_tracks(exclude_dir)
    if checking:
        if args.check_availability:
            return cmd_check_availability(client, [], args.check_availability)
        pools, finished = default_availability_targets(protocol, exclude_dir)
        if not pools and not finished:
            parser.error("--check-availability without ids needs candidate pools (--add-pool) or finished playlists, from a --protocol or --exclude-dir")
        return cmd_check_availability(client, pools, finished)
    if pruning:
        ids = args.prune_unavailable or [p["id"] for p in candidate_pools(protocol, exclude_dir)]
        if not ids:
            parser.error("--prune-unavailable without ids needs candidate pools; add one with --add-pool")
        return cmd_prune_unavailable(client, ids, args.dry_run)
    if args.show:
        return cmd_show(client, args.show)
    if args.sync:
        return cmd_sync(client, args.sync, args.plan, protocol, exclude_dir, args.dry_run, check_lyrics=not args.no_lyrics_check, check_audio=not args.no_audio_check, pin=not args.no_pin, full_replace=args.full_replace)
    if args.finalize:
        return cmd_finalize(client, exclude_dir, args.finalize, pool_ids)
    return cmd_plan(client, args.plan, protocol, exclude_dir, args.dry_run, check_lyrics=not args.no_lyrics_check, check_audio=not args.no_audio_check, pin=not args.no_pin)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (PlaylistUnreadable, CredentialsError, DataApiError, QuotaExceeded, WriteRejected) as exc:
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(2)
