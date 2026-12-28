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
  ok        every track has the same catalogue number, or same opus and number
  check     look first; "note" says why: only the words agree, the composer
            isn't credited, a track gives only a movement's name, a movement
            can't be played, or no performers or composer were given
  no-track  the album is there, but nothing on it is this work
  no-album  no matching album (often another recording or volume exists)
  error     a search failed, or an album that might have the work couldn't
            be read: run it again
"ok" can still miss a movement if the album titles it in some other way.
Prefer no result to a wrong one: many works on a long list won't resolve.

Usage:
    python3 resolve_works.py works.json --out resolved.json
    python3 resolve_works.py works.json --out resolved.json --limit 20   # try a few first

--out gets every work with its "status", "note", "matched_album" and "tracks", each
track as {"query", "videoId", "duration_seconds", "status", "reason"}. Put the ones you choose
in a plan as {"query", "videoId"}. A list of hundreds takes a few minutes the
first time, so run it in the background; it prints counts as it goes. Albums
already read come from the catalog cache.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import ytm
from classical_works import album_match, match_work, work_ids
from match import fold

SEARCH_WORKERS = 6
MAX_ALBUMS = 3  # reissues and similar titles to look through per work
# Titles that name only a movement, as on albums that name the work just on its
# first track: "II. Largo", "IV. Storm", "Allegro ma non troppo", "Sarabande".
# "2. Ave Maria" isn't one: on a recital album that's just the track number.
_NUMERAL = re.compile(r"[IVX]+[.:]\s")
_FIRST = re.compile(r"(?:I|1)\b")
_MOVEMENT_WORDS = frozenset("""adagio adagietto affettuoso air allegro allegretto allemande andante andantino animato
    aria arioso assai badinerie bourree cadenza cantabile chaconne con brio corrente courante di dolce double e ed et
    finale fuga fugue gavotte gigue giga grave grazioso larghetto largo lento loure ma maestoso marcia menuet menuetto
    menuett minuet minuetto moderato molto mosso moto non passacaglia passepied piu poco polonaise prelude preludio
    prestissimo presto quasi recitative rigaudon rondeau rondo sarabande scherzo siciliana siciliano sostenuto
    spirito tempo trio troppo un variation variations vivace vivo and i ii iii iv v vi vii viii ix x""".split())


def load_works(path: str) -> list[dict[str, Any]]:
    works = json.loads(Path(path).read_text())
    if not isinstance(works, list):
        raise ValueError("expected a JSON array of works")
    out = []
    for n, w in enumerate(works, 1):
        if not isinstance(w, dict) or not w.get("work") or not w.get("album"):
            raise ValueError(f'entry {n} needs a "work" and an "album": {w!r}')
        performers = w.get("performers") or []
        performers = [performers] if isinstance(performers, str) else performers
        texts = [w["work"], w["album"], w.get("composer") or "", *(performers if isinstance(performers, list) else [None])]
        if not all(isinstance(t, str) for t in texts):
            raise ValueError(f'entry {n}: "work", "album", "composer" and each of "performers" must be text: {w!r}')
        # A placeholder such as "-" names nobody, and would match every album.
        out.append({**w, "performers": [p for p in performers if fold(p)]})
    return out


def find_albums(client, album: str, performers: list[str]) -> list[dict[str, Any]]:
    """The search's matching albums, closest title first. Raises if the search fails,
    so a network problem isn't reported as a missing album."""
    results = client.search(" ".join([album, *performers[:1]]), filter="albums", limit=20)
    found = [{"browseId": r["browseId"], "title": r.get("title"), "year": r.get("year"),
              "artists": [a["name"] for a in r.get("artists") or [] if a.get("name")]}
             for r in results if r.get("browseId")]
    matching = [a for a in found if album_match(album, performers, a)]
    matching.sort(key=lambda a: SequenceMatcher(None, fold(album), fold(a["title"])).ratio(), reverse=True)
    return matching[:MAX_ALBUMS]


def tracks_on_album(work: dict[str, Any], album: dict[str, Any],
                    tracklist: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """The album's tracks of the work, and the titles of any that can't be played."""
    listing = list(tracklist["tracks"])
    for t in reversed(tracklist["unavailable"]):
        listing.insert(t["after"], t)
    tracks, unavailable, follows = [], [], False
    for t in listing:
        artists = [a["name"] for a in t.get("artists") or [] if a.get("name")] or album["artists"]
        status, reason = match_work(work["work"], work.get("composer"), {"title": t["title"], "artists": artists})
        if status == "no" and follows and _is_later_movement(t["title"]):
            status, reason = "check", "a movement, after a track of this work"
        follows = status != "no"
        if follows and not t.get("videoId"):
            unavailable.append(t["title"])
        elif follows:
            tracks.append({"query": f"{artists[0] if artists else 'Unknown'} - {t['title']}", "videoId": t["videoId"],
                           "duration_seconds": t.get("duration_seconds"), "status": status, "reason": reason})
    return tracks, unavailable


def _is_later_movement(title: str) -> bool:
    ids = work_ids(title)
    if ids["catalogue"] or ids["opus"] or ids["title_number"] or _FIRST.match(title):
        return False
    return bool(_NUMERAL.match(title)) or {w for w in fold(title).split() if not w.isdigit()} <= _MOVEMENT_WORDS


def _missing_numbers(work: str, tracks: list[dict[str, Any]]) -> list[str]:
    """The numbers in a work's catalogue range, such as HWV 348-350, that no track states."""
    stated: dict[str, set[str]] = {}
    for t in tracks:
        for name, numbers in work_ids(t["query"])["catalogue"].items():
            stated.setdefault(name, set()).update(numbers)
    return [f"{name.upper()} {n}" for name, numbers in work_ids(work)["range"].items()
            for n in sorted(numbers - stated.get(name, set()))]


def pick_tracks(work: dict[str, Any], albums: list[dict[str, Any]],
                tracklists: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """The work's result fields, from the album with the most "ok" tracks,
    then the most tracks of the work, then the fewest that can't be played."""
    best, best_rank, gone, sizes = None, (0, 0, 0), [], {}
    unread = [str(a["title"]) for a in albums if a["browseId"] not in tracklists]
    for album in albums:
        if album["browseId"] not in tracklists:
            continue
        tracks, unavailable = tracks_on_album(work, album, tracklists[album["browseId"]])
        gone += unavailable
        sizes[album["browseId"]] = len(tracks) + len(unavailable)
        if not tracks:
            continue
        oks = sum(t["status"] == "ok" for t in tracks)
        rank = (oks, len(tracks), -len(unavailable))
        if rank > best_rank:
            notes = ["see each track's reason"] if oks < len(tracks) else []
            if unavailable:
                notes.append("can't be played: " + "; ".join(unavailable))
            best, best_rank = {"matched_album": album, "tracks": tracks}, rank
    if best:
        if not work["performers"]:
            notes.append("no performers given, so the album could be anyone's")
        if not fold(work.get("composer")):
            notes.append("no composer given, so the work could be another's")
        most = max((n for b, n in sizes.items() if b != best["matched_album"]["browseId"]), default=0)
        absent = _missing_numbers(work["work"], best["tracks"])
        if absent:
            notes.append("no playable track found for " + ", ".join(absent))
        if most > len(best["tracks"]):
            notes.append(f"another album has {most} tracks of it, so this may be incomplete")
        if unread:
            notes.append("couldn't read another album: " + "; ".join(unread))
        return {"status": "check" if notes else "ok", "note": ", and ".join(notes) or None, **best}
    if unread:
        return {"status": "error", "note": "couldn't read: " + "; ".join(unread), "matched_album": None, "tracks": []}
    return {"status": "no-track" if albums else "no-album",
            "note": "can't be played: " + "; ".join(gone) if gone else None,
            "matched_album": albums[0] if albums else None, "tracks": []}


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
        if isinstance(albums, str):
            picked = {"status": "error", "note": albums, "matched_album": None, "tracks": []}
        else:
            picked = pick_tracks(w, albums, tracklists)
        results.append({**w, **picked})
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
    out = Path(args.out)  # checked now, not after minutes of searching
    if out.is_dir() or not os.access(out if out.exists() else out.parent, os.W_OK):
        parser.error(f"can't write to {out}")
    results = resolve_works(ytm.get_reader(), works)
    out.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n")
    for r in results:
        album = f"  [{r['matched_album']['title']}]" if r["matched_album"] else ""
        print(f"{r['status']:<8}  {len(r['tracks']):>2} track(s)  {r.get('composer') or '?'}: {r['work']}{album}"
              + (f"  ({r['note']})" if r["note"] else ""))
    counts = Counter(r["status"] for r in results)
    print(f"\n{len(results)} work(s): " + ", ".join(f"{n} {s}" for s, n in counts.most_common()) + f". Wrote {args.out}")
    return 2 if counts["error"] else 0


if __name__ == "__main__":
    sys.exit(main())
