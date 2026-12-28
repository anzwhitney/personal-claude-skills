#!/usr/bin/env python3
"""Turn a published list of works into YouTube Music tracks, album first.

For lists that name a composer, work, performers and album rather than an
"Artist - Title", such as a classical station's playlist log. For ordinary
"Artist - Title" lists use search_tracks.py or a plan.

Input: a JSON array of objects. "work" and "album" are required:
  {"composer": "Antonio Vivaldi", "work": "Violin Concerto in G minor, RV 315",
   "performers": ["Rachel Podger", "Brecon Baroque"], "album": "Le Quattro Stagioni"}
"performers" may also be one string; put the main performer first, since the
album search uses it. Catalogue numbers, opus, number and key in "work" are
what tell works apart, so keep them.

For each work it searches albums by title and main performer, keeps those
whose title, volume and performer agree, and picks the work's tracks from
them (classical_works.py). Results, per work:
  ok        same catalogue number, or same opus and number
  check     only the words agree, or the composer isn't credited: look first
  no-track  the album is there, but nothing on it is this work
  no-album  no matching album (often another recording or volume exists)
Prefer no result to a wrong one: many works on a long list won't resolve.

Usage:
    python3 resolve_works.py works.json --out resolved.json
    python3 resolve_works.py works.json --out resolved.json --limit 20   # try a few first

--out gets every work with its "status", "matched_album" and "tracks", each track as
{"query", "videoId", "duration_seconds", "reason"}. Put the ones you choose
in a plan as {"query", "videoId"}. A list of hundreds takes a few minutes the
first time, so run it in the background; it prints counts as it goes. Albums
already read come from the catalog cache.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import ytm
from classical_works import album_match, match_work

SEARCH_WORKERS = 6
MAX_ALBUMS = 3  # reissues and similar titles to look through per work


def load_works(path: str) -> list[dict[str, Any]]:
    works = json.loads(Path(path).read_text())
    if not isinstance(works, list):
        raise ValueError("expected a JSON array of works")
    out = []
    for n, w in enumerate(works, 1):
        if not isinstance(w, dict) or not w.get("work") or not w.get("album"):
            raise ValueError(f'entry {n} needs a "work" and an "album": {w!r}')
        performers = w.get("performers") or []
        out.append({**w, "performers": [p for p in ([performers] if isinstance(performers, str) else performers) if p]})
    return out


def find_albums(client, album: str, performers: list[str]) -> list[dict[str, Any]]:
    """The search's matching albums, best first. Raises if the search fails,
    so a network problem isn't reported as a missing album."""
    results = client.search(" ".join([album, *performers[:1]]), filter="albums", limit=20)
    found = [{"browseId": r["browseId"], "title": r.get("title"), "year": r.get("year"),
              "artists": [a["name"] for a in r.get("artists") or [] if a.get("name")]}
             for r in results if r.get("browseId")]
    return [a for a in found if album_match(album, performers, a)][:MAX_ALBUMS]


def pick_tracks(work: dict[str, Any], albums: list[dict[str, Any]],
                tracklists: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """The work's result: the first album with "ok" tracks, else the first
    with "check" ones."""
    best = None
    for album in albums:
        tracks = []
        for t in tracklists.get(album["browseId"], {}).get("tracks", []):
            artists = [a["name"] for a in t.get("artists") or [] if a.get("name")] or album["artists"]
            status, reason = match_work(work["work"], work.get("composer"), {"title": t["title"], "artists": artists})
            if status != "no":
                tracks.append({"query": f"{artists[0] if artists else 'Unknown'} - {t['title']}", "videoId": t["videoId"],
                               "duration_seconds": t.get("duration_seconds"), "status": status, "reason": reason})
        if any(t["status"] == "ok" for t in tracks):
            return {"status": "ok", "album": album, "tracks": [t for t in tracks if t["status"] == "ok"]}
        if tracks and best is None:
            best = {"status": "check", "album": album, "tracks": tracks}
    if best:
        return best
    return {"status": "no-track" if albums else "no-album", "album": albums[0] if albums else None, "tracks": []}


def resolve_works(client, works: list[dict[str, Any]]) -> list[dict[str, Any]]:
    keys = list(dict.fromkeys((w["album"], tuple(w["performers"])) for w in works))
    tick = ytm.progress("searched for albums", len(keys))

    def search(key):
        try:
            return find_albums(client, key[0], list(key[1]))
        except Exception as exc:  # noqa: BLE001 - one failed search shouldn't lose the rest
            return f"{type(exc).__name__}: {exc}"

    found: dict[tuple, Any] = {}
    with ThreadPoolExecutor(max_workers=SEARCH_WORKERS) as pool:
        for key, albums in zip(keys, pool.map(search, keys)):
            found[key] = albums
            tick()
    tracklists = ytm.album_tracklists(
        client, [a["browseId"] for albums in found.values() if isinstance(albums, list) for a in albums])
    results = []
    for w in works:
        albums = found[w["album"], tuple(w["performers"])]
        unread = isinstance(albums, list) and albums and not any(a["browseId"] in tracklists for a in albums)
        if isinstance(albums, str) or unread:
            error = albums if isinstance(albums, str) else "couldn't read the album's tracks"
            results.append({**w, "status": "error", "error": error, "matched_album": None, "tracks": []})
            continue
        picked = pick_tracks(w, albums, tracklists)
        results.append({**w, "status": picked["status"], "matched_album": picked["album"], "tracks": picked["tracks"]})
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("works", metavar="WORKS_JSON")
    parser.add_argument("--out", metavar="JSON", required=True, help="where to write the results")
    parser.add_argument("--limit", type=int, metavar="N", help="only the first N works")
    args = parser.parse_args()
    try:
        works = load_works(args.works)[:args.limit]
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    results = resolve_works(ytm.get_reader(), works)
    Path(args.out).write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n")
    for r in results:
        album = f"  [{r['matched_album']['title']}]" if r["matched_album"] else ""
        print(f"{r['status']:<8}  {len(r['tracks']):>2} track(s)  {r.get('composer') or '?'}: {r['work']}{album}"
              + (f"  {r['error']}" if r.get("error") else ""))
    counts = Counter(r["status"] for r in results)
    print(f"\n{len(results)} work(s): " + ", ".join(f"{n} {s}" for s, n in counts.most_common()) + f". Wrote {args.out}")
    return 2 if counts["error"] else 0


if __name__ == "__main__":
    sys.exit(main())
