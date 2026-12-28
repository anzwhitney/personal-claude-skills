#!/usr/bin/env python3
"""Analyze the audio content of YouTube Music tracks during curation.

Advisory companion to search_tracks.py: resolves tracks, then prints a
compact per-track audio summary so candidates can be judged on how they
actually sound, not just on metadata. Features are cached by videoId (see
audio.py), so re-running on already-analyzed tracks is instant; a cache miss
downloads the audio, analyzes it (~10-20s per track) and deletes it.

Summary columns:
  voc%   share of the track where a voice is detected (any voice, including
         wordless or sampled vocals -- not just lyrics)
  ar     arousal/energy, 1-9 (higher = more energetic)
  rlx    probability the track reads as "relaxed", 0-1
  LU     integrated loudness (LUFS)
  s>e    loudness at the start > end (short-term LUFS over the edge 30s)
  bpm    tempo ("?" = low-confidence estimate, common for ambient)
  key    Camelot code (e.g. 8A); adjacent numbers/letters mix smoothly
  styles top Discogs styles the audio resembles (full list with --json)

--similar-to ranks by how alike the tracks' style profiles are (0-1). It
measures sound/texture, not artist: an artist's ambient track can sit closer
to another artist's ambient track than to its own techno.

Usage:
    python3 analyze_tracks.py "Max Cooper - Repeat" "Nils Frahm - Says"
    python3 analyze_tracks.py --plan plan.json [--transitions]
    python3 analyze_tracks.py --playlist PLxxxx
    python3 analyze_tracks.py --similar-to "Max Cooper - Repeat" "Candidate A - X" "Candidate B - Y"
    python3 analyze_tracks.py --json 9GAEx0WpkG8
    python3 analyze_tracks.py --library --protocol protocol.json   # analysed, not used yet
    python3 analyze_tracks.py --mark-voice ok "Yosi Horikawa - Tono"   # after listening

Positional arguments are "Artist - Title" queries, or bare 11-character
videoIds (ids starting with "-" work too, anywhere a track is expected).
With --plan, tracks are taken from the plan in order (phase headings
included); --transitions then also reports each adjacent pair.

--library lists the tracks that already have a full analysis and aren't used
by a finalized playlist or banned (per the protocol's exclude lists), by
rising arousal. They need no download, so every audio check works on them
anywhere, cloud sessions included.

--queue asks for a full analysis at home instead of analyzing here: it
records the tracks in the private data repo, where the home worker finds
them (see audio_queue.py). Tracks a session could only preview are queued
by themselves. --pools adds every track in the protocol's candidate
pools (build_playlist.py --list-pools), so "--queue --pools --protocol P" gets them analysed
ahead of time.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import audio_queue
from audio import (
    FeatureSource,
    VOICE_VERDICTS,
    audio_unavailable_reason,
    cached_features,
    is_preview,
    load_features_cache,
    set_labels,
    set_voice_verdict,
    voice_verdict,
    style_similarity,
    summary_columns,
    transition,
)
from ytm import (
    VIDEO_ID_RE,
    PlaylistUnreadable,
    UsedTracks,
    entry_label,
    format_mmss,
    get_reader,
    get_used_tracks,
    label_key,
    lookup_videos,
    parse_args_with_video_ids,
    pinned_ids,
    resolve_entry,
    same_length,
)


def resolve_items(client, entries: list) -> list[dict]:
    """Resolve "Artist - Title" queries, bare videoIds or plan entry objects.
    Mismatched resolutions are warned about but still analyzed, labelled
    with what was actually resolved."""
    items = []
    # Bare ids aren't looked up here; pins in plan entry objects are.
    lookups = lookup_videos(client, pinned_ids(e for e in entries if not isinstance(e, str)))
    for entry in entries:
        if isinstance(entry, str) and VIDEO_ID_RE.match(entry):
            items.append({"videoId": entry, "label": entry})
            continue
        track = resolve_entry(client, entry, lookups)
        if track is None:
            print(f"NOT FOUND: {entry_label(entry)!r}", file=sys.stderr)
            continue
        if track["match"]["status"] == "mismatch":
            print(f"MISMATCH: {entry_label(entry)!r} resolved to {track['artist']} - {track['title']!r} "
                  f"({'; '.join(track['match']['problems'])}); pin the intended videoId", file=sys.stderr)
        items.append({"videoId": track["videoId"], "label": f"{track['artist']} - {track['title']}",
                      "duration": track.get("duration_seconds"),
                      "mismatch": track["match"]["status"] == "mismatch"})
    return items


def item_verdict(item: dict) -> str | None:
    """voice_verdict() for an analyzed item, falling back to another upload of
    the same recording when the item has a real "Artist - Title" label."""
    label = item["label"] if item["label"] != item["videoId"] else None
    return voice_verdict(item["videoId"], label, (item.get("features") or {}).get("duration"))


def plan_items(client, plan_path: str) -> list[dict]:
    plan = json.loads(Path(plan_path).read_text())
    items = []
    for phase in plan.get("phases") or plan.get("segments") or []:
        for item in resolve_items(client, phase.get("tracks", [])):
            items.append({**item, "phase": phase["name"]})
    return items


def playlist_items(client, playlist_id: str) -> list[dict]:
    playlist = client.get_playlist(playlist_id, limit=None)
    items = []
    for t in playlist.get("tracks", []):
        if not t.get("videoId"):
            continue
        artists = t.get("artists") or []
        artist = artists[0]["name"] if artists else "Unknown"
        items.append({"videoId": t["videoId"], "label": f"{artist} - {t.get('title')}",
                      "duration": t.get("duration_seconds")})
    return items


def pool_items(client, protocol_path: str) -> list[dict]:
    from build_playlist import candidate_pools, load_protocol, resolve_exclude_dir

    protocol = load_protocol(protocol_path)
    exclude_dir, _ = resolve_exclude_dir(None, protocol, protocol_path)
    return [item for pool in candidate_pools(protocol, exclude_dir)
            for item in playlist_items(client, pool["id"])]


def cmd_queue(client, items: list[dict], priority: str) -> int:
    if not audio_queue.enabled():
        print("can't queue: no private data repo found (or YTM_AUDIO_QUEUE=0)", file=sys.stderr)
        return 2
    # A mismatch was already warned about; don't spend a download on the wrong track.
    wanted = [i for i in items if not i.get("mismatch")
              and (not cached_features(i["videoId"]) or is_preview(cached_features(i["videoId"])))]

    def unnamed(item: dict) -> bool:
        return item["label"] == item["videoId"] or not item.get("duration")

    lookups = lookup_videos(client, [i["videoId"] for i in wanted if unnamed(i)])
    for item in wanted:
        if unnamed(item):
            track = lookups[item["videoId"]]
            if not track:
                print(f"NOT FOUND: {item['videoId']}", file=sys.stderr)
                continue
            item = {**item, "label": f"{track['artist']} - {track['title']}", "duration": track.get("duration_seconds")}
        if audio_queue.add(item["videoId"], item["label"], item["duration"], priority):
            print(f"queued {item['label']} ({item['videoId']})")
    print(f"{audio_queue.added_count()} of {len(items)} track(s) queued; the rest are already analysed "
          "or queued, failed before, or didn't resolve. Run datarepo.sh save to send them.")
    return 0


def library_items(features: dict[str, dict], used: UsedTracks) -> list[dict]:
    """Fully analysed tracks that are free to use, by rising arousal. Uploads
    of one recording appear once; another version of a used or banned title
    stays in, with a note."""
    items: list[dict] = []
    lengths: dict[str, list] = {}
    for video_id, feats in features.items():
        label = feats.get("label")
        if not label or is_preview(feats) or cached_features(video_id) is None:
            continue
        artist, _, title = label.partition(" - ")
        hit = used.match(video_id, artist, title, feats.get("duration"))
        if hit and hit[0] == "same":
            continue
        seen = lengths.setdefault(label_key(label), [])
        if any(same_length(d, feats.get("duration")) for d in seen):
            continue
        seen.append(feats.get("duration"))
        item = {"videoId": video_id, "label": label, "features": feats, "error": None}
        if hit:
            item["note"] = f"another version of {hit[1]['label']!r} ({hit[1]['source']})"
        items.append(item)
    return sorted(items, key=lambda i: i["features"]["arousal"])


def name_unlabelled(client, features: dict[str, dict]) -> dict[str, dict]:
    """The features cache with names looked up for tracks analysed by bare
    videoId, whose cached label is missing or just the id. Without a name a
    track can't be matched against used recordings. Saves the names it finds
    to the cache, so this is slow only once."""
    unnamed = [v for v, f in features.items() if f.get("label") in (None, v) and not is_preview(f)]
    if not unnamed:
        return features
    print(f"looking up the names of {len(unnamed)} track(s) ...", file=sys.stderr)
    tracks = lookup_videos(client, unnamed)
    names = {v: f"{t['artist']} - {t['title']}" for v, t in tracks.items() if t}
    if names:
        set_labels(names)
    return {v: {**f, "label": names.get(v) or f.get("label") or v} for v, f in features.items()}


def segment_counts(items: list[dict], segments: list[dict]) -> list[str]:
    """How many library tracks fall in each segment's usual arousal range."""
    lines = []
    for seg in segments:
        if seg.get("arousal_range"):
            lo, hi = seg["arousal_range"]
            n = sum(lo <= i["features"]["arousal"] <= hi for i in items)
            lines.append(f"  {seg['name']}: {n} within its usual arousal range ({lo}-{hi})")
    return lines


def cmd_library(client, protocol_path: str | None, as_json: bool) -> int:
    from build_playlist import load_protocol, resolve_exclude_dir

    protocol = load_protocol(protocol_path)
    exclude_dir, source = resolve_exclude_dir(None, protocol, protocol_path)
    if exclude_dir:
        print(f"exclude lists: {exclude_dir} ({source})", file=sys.stderr)
    else:
        print("no exclude lists (no --protocol, or it has none): used tracks aren't left out", file=sys.stderr)
    used = get_used_tracks(client, exclude_dir) if exclude_dir else UsedTracks()
    items = library_items(name_unlabelled(client, load_features_cache()), used)
    if as_json:
        print(json.dumps({"tracks": [{**i, "voice_verdict": item_verdict(i)} for i in items]},
                         indent=2, ensure_ascii=False))
        return 0
    for item in items:
        verdict = item_verdict(item)
        print(f"{summary_columns(item['features'])}  {item['label']}  "
              f"[{format_mmss(item['features'].get('duration') or 0)}]  {item['videoId']}"
              + (f"  [you: voice {verdict}]" if verdict else "")
              + (f"  ({item['note']})" if item.get("note") else ""))
    print(f"\n{len(items)} fully analysed track(s) free to use.")
    counts = segment_counts(items, protocol["segments"])
    if counts:
        print("By segment (rough: the ranges overlap, so a track can count for several):")
        print("\n".join(counts))
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("tracks", nargs="*", metavar="TRACK", help='"Artist - Title" query or videoId')
    parser.add_argument("--plan", metavar="PLAN_JSON", help="analyze every track in a plan, in order")
    parser.add_argument("--playlist", metavar="PLAYLIST_ID", help="analyze every track in a live playlist")
    parser.add_argument("--similar-to", metavar="TRACK", help="rank the other tracks by sonic similarity to this one")
    parser.add_argument("--library", action="store_true", help="list fully analysed tracks that are free to use (see above), then exit")
    parser.add_argument("--protocol", metavar="PROTOCOL_JSON", help="with --library or --pools: the protocol whose lists apply")
    parser.add_argument("--pools", action="store_true", help="also take every track in the protocol's candidate pools (build_playlist.py --list-pools)")
    parser.add_argument("--queue", action="store_true", help="queue the tracks for a full analysis at home (see above), then exit")
    parser.add_argument("--priority", choices=audio_queue.PRIORITIES, default="ahead",
                        help="with --queue: 'session' tracks are analysed before 'ahead' ones (default: ahead)")
    parser.add_argument("--transitions", action="store_true", help="also report each adjacent pair (loudness rise, arousal change, tempo, key)")
    parser.add_argument("--json", action="store_true", help="print full feature dicts as JSON instead of the table")
    parser.add_argument("--refresh", action="store_true", help="re-analyze even if cached")
    parser.add_argument("--mark-voice", choices=[*VOICE_VERDICTS, "clear"],
                        help="record your listening verdict for the given tracks, then exit: 'salient' "
                             "(voice that needs restricting), 'ok' (no voice, or only unobtrusive "
                             "background), or 'clear' to forget it. Verdicts override the detector.")
    args = parse_args_with_video_ids(parser, argv)
    if args.pools and not args.protocol:
        parser.error("--pools needs --protocol")
    if args.library and (args.tracks or args.plan or args.playlist or args.pools):
        parser.error("--library lists every free track; don't give it tracks")
    if not (args.library or args.tracks or args.plan or args.playlist or args.pools):
        parser.error("give track queries/videoIds, --plan, --playlist, or --library")
    return args


def main() -> int:
    args = parse_args()
    client = get_reader()
    if args.library:
        return cmd_library(client, args.protocol, args.json)
    items = resolve_items(client, args.tracks)
    if args.plan:
        items += plan_items(client, args.plan)
    if args.playlist:
        items += playlist_items(client, args.playlist)
    if args.pools:
        items += pool_items(client, args.protocol)
    if args.queue:
        return cmd_queue(client, items, args.priority)
    if args.mark_voice:
        verdict = None if args.mark_voice == "clear" else args.mark_voice
        for item in items:
            label = item["label"]
            if label == item["videoId"]:
                label = (cached_features(item["videoId"]) or {}).get("label") or label
            set_voice_verdict(item["videoId"], verdict, label)
            print(f"voice {args.mark_voice}: {label} ({item['videoId']})")
        return 0 if items else 2
    ref = None
    if args.similar_to:
        refs = resolve_items(client, [args.similar_to])
        if not refs:
            return 2
        ref = refs[0]

    # Cached tracks need no audio dependencies; only misses do.
    everything = ([ref] if ref else []) + items
    reason = audio_unavailable_reason()
    if reason and ref:
        print(f"--similar-to needs the full audio install: {reason}", file=sys.stderr)
        return 3
    misses = {i["videoId"] for i in everything if args.refresh or not cached_features(i["videoId"])} if reason else set()
    if misses:
        print(reason, file=sys.stderr)

    source = FeatureSource(refresh=args.refresh)
    for item in everything:
        if item["videoId"] in misses:
            item["features"], item["error"] = None, "not cached, and audio analysis isn't installed"
            continue
        label = item["label"] if item["label"] != item["videoId"] else None
        feats, err = source.get(item["videoId"], label, item.get("duration"))
        item["features"], item["error"] = feats, err
        if feats and item["label"] == item["videoId"] and feats.get("label"):
            item["label"] = feats["label"]
        if len(items) > 3 and not args.json:
            print(f"  analyzed {item['label']}" + (f" (FAILED: {err})" if err else ""), file=sys.stderr)

    if ref and ref["error"]:
        print(f"can't compare against {ref['label']}: {ref['error']}", file=sys.stderr)
        return 2
    if ref:
        for item in items:
            item["similarity"] = style_similarity(ref["videoId"], item["videoId"]) if item["features"] else None
        items.sort(key=lambda i: -1 if i["similarity"] is None else i["similarity"], reverse=True)

    pairs = []
    if args.transitions:
        for a, b in zip(items, items[1:]):
            if a["features"] and b["features"]:
                pairs.append({"from": a["label"], "to": b["label"], **transition(a["features"], b["features"])})

    if args.json:
        out = {"tracks": [{**i, "voice_verdict": item_verdict(i)} for i in items]}
        if ref:
            out["reference"] = ref
        if args.transitions:
            out["transitions"] = pairs
        print(json.dumps(out, indent=2, ensure_ascii=False))
    else:
        if ref:
            print(f"Reference: {summary_columns(ref['features'])}  {ref['label']}\n")
        phase = None
        for item in items:
            if item.get("phase") and item["phase"] != phase:
                phase = item["phase"]
                print(f"--- {phase} ---")
            sim = f"sim{item['similarity']:5.2f} " if item.get("similarity") is not None else ("sim   ?  " if ref else "")
            err = f"  [{item['error']}]" if item["error"] else ""
            verdict = item_verdict(item)
            heard = f"  [you: voice {verdict}]" if verdict else ""
            print(f"{sim}{summary_columns(item['features'])}  {item['label']}{heard}{err}")
        if pairs:
            print("\nTransitions (next start vs previous track's level in LU, arousal change, tempo ratio, Camelot key steps):")
            for p in pairs:
                tempo = "?" if p["tempo_ratio"] is None else f"{p['tempo_ratio']:.2f}"
                keyd = "?" if p["key_distance"] is None else p["key_distance"]
                jump = "?" if p["loudness_rise_lu"] is None else f"{p['loudness_rise_lu']:+.1f}"
                edges = "  (preview: edges not checked)" if p["preview"] else ""
                print(f"  {jump:>6}LU  ar{p['arousal_delta']:+5.1f}  tempo {tempo:>4}  key {keyd}  "
                      f"{p['from']}  ->  {p['to']}{edges}")

    failed = [i for i in items if i["error"]]
    return 3 if misses else 2 if failed else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except PlaylistUnreadable as exc:
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(2)
