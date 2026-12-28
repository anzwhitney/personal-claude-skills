"""Pure (no-network) matching of a listed classical work against an album's tracks.

Published track lists (radio logs, programme notes) name a composer, a work,
performers and an album, not an "Artist - Title". One work is usually several
tracks ("...: I. Allegro", "...: II. Largo"), so resolve_works.py finds the
album first, then uses this module to pick the work's tracks from it.

A work is identified by what its title states: catalogue numbers (BWV 1007,
RV 315, K. 331), opus and number (Op. 8 No. 2), key (G minor), and otherwise
its words. Anything stated on both sides that disagrees rules a track out;
something stated on one side only doesn't.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any

from match import _BRACKETS, _artist_norm, artist_match, fold, numbers, parse_title

# Catalogue abbreviations of more than one letter, longest first so the regex
# tries "buxwv" before "wv". One-letter ones are listed in _CATALOGUE_RE.
_LONG = "|".join(sorted("bwv buxwv rv hwv twv swv wwv zwv fwv gwv wq woo hob kv kk kp wv".split(), key=len, reverse=True))
# Other spellings of a catalogue's name. "K" is Köchel for Mozart and
# Kirkpatrick for Scarlatti; both sides name the same composer, so it's safe.
_CATALOGUE_ALIASES = {"kv": "k", "kk": "k"}
# A one-letter catalogue needs its dot or a space before the number, in
# capitals: "K. 331", "D 960". Thematic numbers keep their other half: "TWV
# 43:G2", "Hob. XVI:52"; but "HWV 349: 1. Allegro" is HWV 349, movement 1.
_CATALOGUE_RE = re.compile(
    rf"\b(?:(?i:({_LONG}))\.?\s*|(?<!\bin )([KDZLSGHPBFMRT])(?:\.\s*|\s+))"
    r"((?:[IVXivx]+[a-z]?\s*:\s*)?\d+(?::[A-Za-z]*\d+)?[a-z]?)\b")
# The rest of a range, as in "HWV 348-350". "K. 3-4. Allegro" isn't one.
_RANGE_RE = re.compile(r"[-–](\d+)\b(?!\.)")
_LONGEST_RANGE = 50
_OPUS_RE = re.compile(r"\bop(?:us|\.)?\s*(?:posth\.?\s*)?(\d+)(?:\s*[/,]?\s*(?:n(?:o|r|um)\.?\s*|#\s*|(?<=/)\s*)(\d+))?", re.IGNORECASE)
_NUMBER_RE = re.compile(r"(?:\b(?:no|nr|num)\b\.?|#)\s*(\d+)", re.IGNORECASE)
_KEY_RE = re.compile(
    r"\b(?:in|en)\s+([A-H])(?:[\s-]*(sharp|flat|♯|♭|#|b(?=\s|$)))?(?:[\s-]*(major|minor|maj|min|dur|moll)\b)?(?![\w'’])",
    re.IGNORECASE)
_VOLUME_RE = re.compile(r"\b(?:vol(?:ume)?|book|part|pt|disc|cd)\b\.?\s*(\d+|[ivx]+)\b", re.IGNORECASE)
_STOPWORDS = frozenset("""a an the and or in of for from to with by on no nr op opus major minor flat sharp
    de la le les des du et der die das und fur il lo e per i ii iii iv v vi vii viii ix x""".split())


def work_ids(title: str) -> dict[str, Any]:
    """The identifiers a title states: {"catalogue": {name: {numbers}},
    "range", "opus", "opus_number", "title_number", "key"}, each empty or None
    when absent. "Concerto No. 3, Op. 8 No. 2" has title_number 3, opus_number 2.
    For "HWV 348-350", catalogue has just 348, and range has all three."""
    catalogue: dict[str, set[str]] = {}
    ranges: dict[str, set[str]] = {}
    for m in _CATALOGUE_RE.finditer(title):
        name = (m.group(1) or m.group(2)).lower()
        name = _CATALOGUE_ALIASES.get(name, name)
        number = re.sub(r"\s", "", m.group(3)).lower()
        catalogue.setdefault(name, set()).add(number)
        last = _RANGE_RE.match(title, m.end())
        if last and number.isdigit() and int(number) < int(last.group(1)) <= int(number) + _LONGEST_RANGE:
            ranges.setdefault(name, set()).update(str(n) for n in range(int(number), int(last.group(1)) + 1))
    opus = _OPUS_RE.search(title)
    number = _NUMBER_RE.search(_OPUS_RE.sub(" ", title))
    return {"catalogue": catalogue, "range": ranges, "opus": int(opus.group(1)) if opus else None,
            "opus_number": int(opus.group(2)) if opus and opus.group(2) else None,
            "title_number": int(number.group(1)) if number else None, "key": _key(title)}


def _all_numbers(ids: dict[str, Any]) -> set[int]:
    return {ids["opus_number"], ids["title_number"]} - {None}


def _key(title: str) -> tuple[str, str | None] | None:
    """("bb", "major"), with mode None when unstated (an upper-case bare
    letter such as "in F" is only read as a key when written in capitals)."""
    for m in _KEY_RE.finditer(title):
        note, accidental, mode = m.groups()
        if not (accidental or mode) and not note.isupper():
            continue
        if note.upper() == "A" and not (accidental or mode) and title[m.end():].strip()[:1].isalpha():
            continue  # "in A Landscape"
        sign = {"sharp": "#", "♯": "#", "#": "#", "flat": "b", "♭": "b", "b": "b"}.get((accidental or "").lower(), "")
        mode = {"maj": "major", "dur": "major", "min": "minor", "moll": "minor"}.get((mode or "").lower(),
                                                                                    (mode or "").lower() or None)
        return note.lower() + sign, mode
    return None


def _same_catalogue(work: dict[str, Any], track: dict[str, Any]) -> dict[str, set[str]]:
    """The catalogue numbers both state, by catalogue. A listed range means all
    of its pieces; a track titled with one is still only one of them."""
    both = {n: (work["catalogue"][n] | work["range"].get(n, set())) & track["catalogue"][n]
            for n in work["catalogue"].keys() & track["catalogue"].keys()}
    return {name: numbers for name, numbers in both.items() if numbers}


def _numbers_differ(work: dict[str, Any], track: dict[str, Any]) -> bool:
    if any(work[n] and track[n] and work[n] != track[n] for n in ("opus_number", "title_number")):
        return True
    # "Concerto No. 8, Op. 6" and "Op. 6 No. 8" are the same numbering.
    a, b = _all_numbers(work), _all_numbers(track)
    return bool(work["opus"] is not None and work["opus"] == track["opus"] and a and b and not a & b)


def conflict(work: dict[str, Any], track: dict[str, Any]) -> str | None:
    """Why two work_ids() can't be the same work, or None."""
    same = _same_catalogue(work, track)
    for name in work["catalogue"].keys() & track["catalogue"].keys():
        if name not in same:
            return f"{name.upper()} differs"
    if work["opus"] is not None and track["opus"] is not None and work["opus"] != track["opus"]:
        return "opus differs"
    if not same and _numbers_differ(work, track):
        return "number differs"
    if work["key"] and track["key"]:
        (note_a, mode_a), (note_b, mode_b) = work["key"], track["key"]
        if note_a != note_b or (mode_a and mode_b and mode_a != mode_b):
            return "key differs"
    return None


def _words(text: str, composer: str | None = None) -> set[str]:
    drop = _STOPWORDS | set(fold(composer).split())
    return {w for w in fold(text).split() if w not in drop and not w.isdigit()}


def match_work(work: str, composer: str | None, track: dict[str, Any]) -> tuple[str, str]:
    """("ok" | "check" | "no", reason) for one album track.

    "ok": same catalogue number, or same opus and number. "check": only the
    words agree, the composer isn't credited, or the track may be another
    piece with the same catalogue number. Listen or look before using."""
    title = track.get("title") or ""
    ids, track_ids = work_ids(work), work_ids(title)
    clash = conflict(ids, track_ids)
    if clash:
        return "no", clash
    credited = composer is None or _composer_named(composer, title, track.get("artists") or [])
    for name, shared in _same_catalogue(ids, track_ids).items():
        # The track's number may be a movement ("BWV 140: No. 1, Chorus"), or
        # another piece of a set with one catalogue number ("D 899: No. 1").
        # "Cantata No. 140, BWV 140" isn't in a set: its number is the catalogue's.
        if str(ids["title_number"]) not in shared and _numbers_differ(ids, track_ids):
            return "check", f"same {name.upper()}, but the number differs"
        return ("ok", f"same {name.upper()}") if credited else ("check", "composer not credited")
    if ids["opus"] is not None and ids["opus"] == track_ids["opus"] and _all_numbers(ids) & _all_numbers(track_ids):
        return ("ok", "same opus and number") if credited else ("check", "composer not credited")
    words = _words(_strip_ids(work), composer)
    if words and words <= _words(title, composer):
        return "check", "same words" + ("" if credited else ", composer not credited")
    return "no", "not the same work"


def _strip_ids(title: str) -> str:
    return _KEY_RE.sub(" ", _OPUS_RE.sub(" ", _CATALOGUE_RE.sub(" ", title)))


def _composer_named(composer: str, title: str, artists: list[str]) -> bool:
    """Whether the title or an artist's name has the composer's surname. For
    the Bachs and other shared surnames, the forenames written before it must
    also agree on the initials, if any mention has them. An ensemble such as
    "Bach Collegium Japan" doesn't count."""
    names = fold(composer).split()
    if not names:
        return True
    surname = names[-1]
    ours = "".join(n[0] for n in names[:-1])
    mentions = [a for a in (fold(a).split() for a in artists) if a and a[-1] == surname]
    mentions += [p[:p.index(surname) + 1] for p in (fold(p).split() for p in re.split(r"[:;,()\[\]]", title)) if surname in p]
    initials = ["".join(n[0] for n in m[:-1]) for m in mentions]
    return bool(initials) and any(ours.startswith(t) or t.startswith(ours) for t in [t for t in initials if t] or [""])


def album_match(album: str, performers: list[str], candidate: dict[str, Any]) -> bool:
    """Whether an album search result ({"title", "artists": [names]}) is the
    listed album: a listed performer is credited, the volume and other numbers
    agree, and one title contains the other or nearly equals it."""
    if performers and not any(artist_match(p, [a])[0] != "none" or _artist_norm(p) in _artist_norm(a)
                              for p in performers for a in candidate["artists"]):
        return False
    title = candidate["title"] or ""
    volumes = [[numbers(fold(v))[:1] for v in _VOLUME_RE.findall(t)] for t in (album, title)]
    if volumes[0] != volumes[1]:
        return False
    ours, theirs = (_album_cores(t) for t in (album, title))
    for a in ours:
        for b in theirs:
            if numbers(a) != numbers(b):
                continue
            if a == b or _contains(a, b) or _contains(b, a) or SequenceMatcher(None, a, b).ratio() >= 0.85:
                return True
    return False


def _album_cores(title: str) -> set[str]:
    bare = _BRACKETS.sub(" ", title)
    # Also without a composer prefix: "Telemann: Tafelmusik".
    return {c for c in {fold(title), fold(bare), fold(bare.partition(":")[2]), *parse_title(title)[0]} if c}


def _contains(longer: str, shorter: str) -> bool:
    """Whole-word containment, of at least two words: "Water Music" in
    "Handel Water Music", but not "Bach" in "Bach Cello Suites"."""
    return len(shorter.split()) >= 2 and f" {shorter} " in f" {longer} "
