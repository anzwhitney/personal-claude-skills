#!/usr/bin/env python3
"""Resolve free-text track queries to concrete YouTube Music tracks.

Standalone utility used during curation to test candidate tracks before
committing them to a playlist plan (see build_playlist.py), using the same
verified resolution as build_playlist.py: candidates are scored against the
query's artist and title, and escalation goes from the songs search to the
artist's album tracklists to videos until one matches.

By default prints one best-match object per query, in input order (`null`
for unresolved queries). Each has a "match" verdict -- "ok", "close" (fuzzy;
check it) or "mismatch" (wrong artist/title; don't use it as-is) -- plus
notes such as equally good versions of different lengths. Pass -n/--limit
> 1 to audition ranked candidates instead; output becomes one
{"query", "candidates": [...]} object per query. --deep always includes the
artist's catalog (every release carrying the title), e.g. to choose between
an album and a compilation version.

Once you've picked a track, pin it in the plan as
{"query": "Artist - Title", "videoId": "..."}.

Usage:
    python3 search_tracks.py "Max Cooper - Repeat" "Stars of the Lid - Requiem for Dying Mothers"
    python3 search_tracks.py -n 5 "Max Cooper - Repeat"
    python3 search_tracks.py -n 10 --deep "Max Cooper - Pulse At The Centre Of Being"
    python3 search_tracks.py --album "Unspoken Words" "Max Cooper - Pulse At The Centre Of Being"
"""
from __future__ import annotations

import argparse
import json
import sys

from match import parse_duration
from ytm import get_reader, resolve_candidates, resolve_entry

KEYS = ("query", "videoId", "title", "artist", "artists", "album", "duration_seconds", "matched_filter", "match")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("queries", nargs="+", metavar="QUERY", help='e.g. "Artist - Title"')
    parser.add_argument("-n", "--limit", type=int, default=1, help="candidates to show per query (default 1)")
    parser.add_argument("--deep", action="store_true", help="always search the artist's album tracklists too")
    parser.add_argument("--album", help="album hint (prefer/require this album)")
    parser.add_argument("--duration", help='duration hint, "m:ss" or seconds')
    args = parser.parse_args()

    client = get_reader()
    duration = parse_duration(args.duration)

    if args.limit == 1 and not args.deep:
        results = [resolve_entry(client, {"query": q, "album": args.album, "duration": duration}) for q in args.queries]
        results = [{k: r.get(k) for k in (*KEYS, "alternatives")} if r else None for r in results]
        print(json.dumps(results, indent=2, ensure_ascii=False))
        misses = [q for r, q in zip(results, args.queries) if r is None]
        mismatched = [q for r, q in zip(results, args.queries) if r and r["match"]["status"] == "mismatch"]
    else:
        results = [{"query": q, "candidates": [{k: c.get(k) for k in KEYS} for c in resolve_candidates(
            client, q, limit=args.limit, album=args.album, duration=duration, deep=args.deep)]}
            for q in args.queries]
        print(json.dumps(results, indent=2, ensure_ascii=False))
        misses = [r["query"] for r in results if not r["candidates"]]
        mismatched = [r["query"] for r in results if r["candidates"] and r["candidates"][0]["match"]["status"] == "mismatch"]

    if misses:
        print(f"\n{len(misses)} unresolved: {misses}", file=sys.stderr)
    if mismatched:
        print(f"\n{len(mismatched)} with no matching track (best candidate is a MISMATCH): {mismatched}", file=sys.stderr)
    return 2 if misses or mismatched else 0


if __name__ == "__main__":
    sys.exit(main())
