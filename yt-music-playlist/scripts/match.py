"""Pure (no-network) matching of resolved tracks against "Artist - Title" queries.

YouTube Music search is fuzzy and its result order shuffles between calls, so
the top hit is often a different track by the same artist (e.g. "Max Cooper -
Four Tones Reflected" top-hitting "Four Tone Reflections"). This module scores
every candidate against the parsed query instead of trusting rank, and says
whether the best one actually matches.

A match compares *normalized* strings: accents folded (Zoë -> zoe), case and
punctuation dropped, "&" -> "and", a leading "The" dropped from artists, and
descriptive title suffixes such as "(2008 Digital Remaster)", "(feat. X)" or
"- Official Video" stripped. Suffixes that denote a different recording
("Live", "Remix", "Edit", ...) are kept as *version tags*: a candidate with a
tag the query didn't ask for, or lacking one the query asked for, is a
mismatch (put the tag in the query, or pin the variant, to accept it).

A query without " - " ("Max Cooper The Missing Piece", "Max Cooper Penrose
Tiling Unspoken Words") matches when the result's title and one of its
artists both occur in it as whole words; words left over that aren't the
result's artist, album or version tags make it only "close". Without an
artist in it, such a query must equal the result's title.

Titles that are near-identical but differ in a number ("Piano IV" vs
"Piano II") are different tracks: a mismatch, however similar.

Statuses, from match_track():
  "ok"       artist and title match.
  "close"    match only after fuzzy comparison (ratio >= FUZZY_OK) -- usually
             spelling, e.g. Centre/Center -- or a dash-less query with
             unexplained words. Advisory.
  "mismatch" artist or title differs, the version tags differ (e.g. a Live
             or Remix variant), or an album/duration hint isn't met.
             Blocking in build_playlist.py.

This verifies a query against a search result. Recognizing the same
recording across videoIds (for no-reuse and duplicate checks) is a different
job, done by ytm.track_key() with its own normalizer.
"""
from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Any

FUZZY_OK = 0.9
DURATION_TOLERANCE_SECONDS = 10

# Words in a bracketed/dashed title suffix that mean a different recording.
VERSION_TAGS = (
    "live", "remix", "mix", "edit", "version", "acoustic", "instrumental", "reprise",
    "demo", "rework", "reworked", "extended", "radio", "session", "sessions", "cover",
    "piano", "orchestral", "rmx", "dub", "vip", "unplugged", "interlude", "a cappella",
    "acapella", "slowed", "sped up", "reimagined", "loop", "looped",
)
# "(1 Hour)", "- 10 Hours", "(2 hrs)": a looped long-form upload, not the track.
_HOURS = re.compile(r"\b(\d+)\s*(?:hour|hours|hr|hrs)\b")
# Words that, leading a " - suffix", mark it as not changing the recording.
NEUTRAL_SUFFIX_WORDS = (
    "remaster", "remastered", "feat", "ft", "featuring", "with", "official", "audio",
    "video", "lyric", "lyrics", "visualizer", "visualiser", "from", "original", "album",
    "mono", "stereo", "bonus", "explicit", "clean", "hd", "hq", "4k", "soundtrack", "ost",
    "music", "digital", "deluxe", "single", "prod",
)
_BRACKETS = re.compile(r"[\(\[\{]([^\)\]\}]*)[\)\]\}]")
_TOPIC = re.compile(r"\s*-\s*topic$|vevo$", re.IGNORECASE)
_ARTIST_SPLIT = re.compile(r"\s*(?:,|&|\band\b|\bx\b|\bfeat\.?|\bft\.?|\bfeaturing\b|\bwith\b|\bvs\.?)\s*")


def fold(text: str | None) -> str:
    """Accent-fold, casefold, unify punctuation, collapse whitespace."""
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.casefold().replace("&", " and ").replace("’", "'").replace("‘", "'")
    text = re.sub(r"[^\w\s]", " ", text.replace("'", ""))
    return re.sub(r"\s+", " ", text).strip()


def _tags_in(fragment: str) -> set[str]:
    f = f" {fold(fragment)} "
    tags = {t for t in VERSION_TAGS if f" {t} " in f}
    tags |= {f"{n} hour" for n in _HOURS.findall(f)}
    # "original mix" / "album version" / "single version" denote the plain recording.
    if "original mix" in f or "album version" in f or "single version" in f or "original version" in f:
        tags -= {"mix", "version"}
    return tags


def _is_descriptor(fragment: str) -> bool:
    f = fold(fragment)
    words = f.split()
    if not words:
        return True
    return bool(_tags_in(fragment)) or words[0] in NEUTRAL_SUFFIX_WORDS or bool(re.fullmatch(r"\d{4}", words[0]))


def parse_title(title: str | None) -> tuple[set[str], set[str]]:
    """Return (core title variants, version tags) for a track title.

    Bracketed groups are always dropped from the core (their version words
    become tags). A " - suffix" is dropped when it's a descriptor; otherwise
    each " - "-separated part is offered as an alternative core, so
    "サザン・... (ライヴ) - Southern Jukebox Music (Live ...)" still offers
    "southern jukebox music".
    """
    title = title or ""
    tags: set[str] = set()
    for group in _BRACKETS.findall(title):
        tags |= _tags_in(group)
    bare = _BRACKETS.sub(" ", title)
    parts = [p for p in re.split(r"\s+[-–—]\s+", bare) if p.strip()]
    kept: list[str] = []
    for i, part in enumerate(parts):
        if i > 0 and _is_descriptor(part):
            tags |= _tags_in(part)
        else:
            kept.append(part)
    cores = {fold(" ".join(kept))} | {fold(p) for p in kept}
    return {c for c in cores if c}, tags


_MOVEMENT_PREFIX = re.compile(r"^\s*(?:[IVXivx]+|\d+)\.\s+(?=\S)")
_COMPOSER_PREFIX = re.compile(r"^([^:]+):\s*(\S.*)$")


def candidate_cores(title: str | None, artists: list[str] = ()) -> set[str]:
    """parse_title()'s cores for a search result's title, plus the title
    without a movement number ("III. Break" -> "break") or a composer prefix
    naming one of its artists ("Richter: Autumn 1 (2022)" by Max Richter ->
    "autumn 1"). Only results get these extra cores, so a query's own number
    or prefix still has to match."""
    cores, _ = parse_title(title)
    title = title or ""
    stripped = _MOVEMENT_PREFIX.sub("", title)
    if stripped != title:
        cores |= parse_title(stripped)[0]
    m = _COMPOSER_PREFIX.match(title)
    if m:
        prefix = fold(m.group(1)).split()
        artist_words = {w for a in artists for w in _artist_norm(a).split()}
        if prefix and set(prefix) <= artist_words:
            cores |= parse_title(m.group(2))[0]
    return cores


def parse_query(query: str) -> tuple[str | None, str]:
    """Split "Artist - Title" on the first " - ". (None, query) if no separator."""
    m = re.split(r"\s+[-–—]\s+", query.strip(), maxsplit=1)
    if len(m) == 2 and m[0].strip() and m[1].strip():
        return m[0].strip(), m[1].strip()
    return None, query.strip()


def _artist_norm(name: str) -> str:
    n = fold(_TOPIC.sub("", name or ""))
    return n[4:] if n.startswith("the ") else n


def _artist_parts(name: str) -> list[str]:
    return [p for p in (_artist_norm(x) for x in _ARTIST_SPLIT.split(name or "")) if p]


def artist_match(query_artist: str, candidate_artists: list[str]) -> tuple[str, str | None]:
    """("primary" | "credited" | "close" | "none", note).

    "primary": the query's (first) artist is the candidate's first artist.
    "credited": it's one of the candidate's other credited artists.
    """
    q_full = _artist_norm(query_artist)
    q_first = (_artist_parts(query_artist) or [q_full])[0]
    cands = [_artist_norm(a) for a in candidate_artists if a]
    cand_parts = [p for a in candidate_artists for p in _artist_parts(a)]
    if not cands:
        return "none", None
    first_parts = _artist_parts(candidate_artists[0])
    if q_full == cands[0] or q_first in first_parts[:1]:
        return "primary", None
    if q_full in cands or q_first in cand_parts:
        return "credited", f"{query_artist!r} is credited, but the primary artist is {candidate_artists[0]!r}"
    best = max(SequenceMatcher(None, q_first, c).ratio() for c in cand_parts + cands)
    if best >= FUZZY_OK:
        return "close", f"artist only approximately matches ({', '.join(candidate_artists)})"
    return "none", None


_ROMAN = {r: i for i, r in enumerate(
    "i ii iii iv v vi vii viii ix x xi xii xiii xiv xv xvi xvii xviii xix xx".split(), 1)}


def numbers(core: str) -> list[int]:
    """The number tokens in a folded title, arabic or roman (i-xx), as values."""
    return [int(w) if w.isdigit() else _ROMAN[w] for w in core.split() if w.isdigit() or w in _ROMAN]


def title_match(query_title: str, candidate_title: str, candidate_album: str | None = None,
                candidate_artists: list[str] = ()) -> tuple[str, float]:
    """("exact" | "close" | "number" | "none", similarity) on core titles.

    "number": the titles are near-identical but a number differs ("Piano IV"
    vs "Piano II", "Autumn Music 2" vs "1") -- a different track, however
    high the similarity."""
    q_cores, _ = parse_title(query_title)
    c_cores = candidate_cores(candidate_title, candidate_artists)
    if q_cores & c_cores:
        return "exact", 1.0
    # Query padded with album words, e.g. "Pulse At The Centre Of Being Unspoken Words".
    if candidate_album:
        album = fold(candidate_album)
        if any(f"{c} {album}" in q_cores for c in c_cores):
            return "exact", 1.0
    best, q, c = max(((SequenceMatcher(None, q, c).ratio(), q, c) for q in q_cores for c in c_cores),
                     default=(0.0, "", ""))
    if best < FUZZY_OK:
        return "none", best
    return ("number" if numbers(q) != numbers(c) else "close"), best


def _find(words: list[str], seq: list[str], taken: set[int] = frozenset()) -> list[range]:
    """Every position where seq occurs contiguously in words, avoiding taken."""
    n = len(seq)
    return [range(i, i + n) for i in range(len(words) - n + 1)
            if n and words[i:i + n] == seq and not taken.intersection(range(i, i + n))]


def dashless_match(query: str, title: str, artists: list[str], album: str | None) -> tuple[str, str, bool] | None:
    """Match a query written without " - ", e.g. "Max Cooper The Missing
    Piece" or "Max Cooper Penrose Tiling Unspoken Words": the result's title
    and one of its artists must each occur in the query as whole words.

    Returns (artist_kind, title_kind, adjacent) or None if the query doesn't
    contain both. title_kind is "exact" when every remaining word is
    accounted for by the result's artists, album or version tags, else
    "close" (e.g. "Wolfgang Voigt Gas Pop 1" for Gas's "Pop 1": "wolfgang
    voigt" is unexplained). adjacent: the artist and title sit next to each
    other in the query, as written ("Max Cooper Penrose Tiling Unspoken
    Words" reads as artist, title, album -- so Penrose Tiling, not the
    track "Unspoken Words", is the one asked for)."""
    words = fold(query).split()
    known = {w for a in artists for w in _artist_norm(a).split()} | set(fold(album).split())
    known |= {w for tag in parse_title(title)[1] for w in tag.split()}
    found: list[tuple[str, str, bool]] = []
    for core in candidate_cores(title, artists):
        for t_span in _find(words, core.split()):
            for i, artist in enumerate(artists):
                for part in dict.fromkeys([_artist_norm(artist), *_artist_parts(artist)]):
                    for a_span in _find(words, part.split(), set(t_span)):
                        rest = {w for j, w in enumerate(words) if j not in t_span and j not in a_span}
                        adjacent = a_span.stop == t_span.start or t_span.stop == a_span.start
                        found.append(("primary" if i == 0 else "credited", "exact" if rest <= known else "close",
                                      adjacent))
    return max(found, key=lambda f: (f[1] == "exact", f[0] == "primary", f[2]), default=None)


def artist_in_query(query: str, artist: str) -> bool:
    """Whether an artist's name occurs as whole words in a query, e.g.
    "Tibetan Eclipse" in "Tibetan Eclipse Thunder Bliss"."""
    return bool(_artist_norm(artist)) and bool(_find(fold(query).split(), _artist_norm(artist).split()))


def parse_duration(value: Any) -> int | None:
    """Accept seconds (int/str) or "m:ss"."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return int(value)
    s = str(value).strip()
    if ":" in s:
        total = 0
        for part in s.split(":"):
            total = total * 60 + int(part)
        return total
    return int(s)


def match_track(query: str | None, candidate: dict[str, Any], album_hint: str | None = None,
                duration_hint: int | None = None) -> dict[str, Any]:
    """Score one candidate track dict (keys: title, artists, album,
    duration_seconds) against a query and optional hints.

    Returns {"status", "score", "problems", "notes"}; "problems" make the
    status "mismatch", "notes" are advisory.
    """
    problems: list[str] = []
    notes: list[str] = []
    if not query:
        return {"status": "ok", "score": 0.0, "problems": [], "notes": ["no query to verify against"]}

    q_artist, q_title = parse_query(query)
    title = candidate.get("title") or ""
    artists = candidate.get("artists") or ([candidate["artist"]] if candidate.get("artist") else [])
    album = candidate.get("album")
    score = 0.0
    close = False

    dashless = dashless_match(query, title, artists, album) if q_artist is None else None
    if dashless:
        a_kind, t_kind, adjacent = dashless
        if adjacent:
            score += 0.5
        if a_kind == "credited":
            notes.append(f"query names a credited artist, but the primary artist is {artists[0]!r}")
        if t_kind == "close":
            notes.append("query has words the result doesn't explain (not its artist, title or album)")
            close = True
    elif q_artist is None:
        notes.append('query has no "Artist - Title" separator; artist not verified')
        a_kind = "primary"
    else:
        a_kind, a_note = artist_match(q_artist, artists)
        if a_kind == "none":
            problems.append(f"artist {', '.join(artists) or '?'!r} != {q_artist!r}")
        elif a_note:
            notes.append(a_note)
        close = close or a_kind == "close"
    score += {"primary": 4, "credited": 3, "close": 2, "none": 0}[a_kind]

    t_kind, t_sim = (dashless[1], 1.0) if dashless else title_match(q_title, title, album, artists)
    if t_kind == "none":
        problems.append(f"title {title!r} != {q_title!r}")
    elif t_kind == "number":
        problems.append(f"title {title!r} != {q_title!r} (number differs)")
    elif t_kind == "close" and not dashless:
        notes.append(f"title only approximately matches ({t_sim:.0%})")
        close = True
    score += 4 * t_sim

    _, q_tags = parse_title(q_title)
    _, c_tags = parse_title(title)
    if dashless:  # a tag's words anywhere in the query ask for it
        words = set(fold(query).split())
        q_tags |= {t for t in c_tags if set(t.split()) <= words}
    if q_tags - c_tags:
        problems.append(f"query asks for {', '.join(sorted(q_tags - c_tags))} version, got {title!r}")
    extra = c_tags - q_tags
    if extra:
        problems.append(f"{title!r} is a {'/'.join(sorted(extra))} variant the query didn't ask for")
        score -= 1

    if album_hint:
        if album and (fold(album_hint) == fold(album) or fold(album_hint) in fold(album)):
            score += 1
        else:
            problems.append(f"album {album!r} != hint {album_hint!r}")
    if duration_hint is not None:
        dur = candidate.get("duration_seconds")
        if dur is not None:
            off = abs(dur - duration_hint)
            score -= min(off, 600) / 600
            if off > DURATION_TOLERANCE_SECONDS:
                problems.append(f"duration {_mmss(dur)} != hint {_mmss(duration_hint)}")

    status = "mismatch" if problems else ("close" if close else "ok")
    return {"status": status, "score": round(score, 3), "problems": problems, "notes": notes}


def rank_candidates(query: str | None, candidates: list[dict[str, Any]], album_hint: str | None = None,
                    duration_hint: int | None = None) -> list[dict[str, Any]]:
    """Attach a "match" dict to each candidate and sort best-first.

    Order: ok < close < mismatch, then score, then songs over videos, then
    the original (search) order. Stable, so equal candidates keep rank order.
    """
    status_rank = {"ok": 0, "close": 1, "mismatch": 2}
    for c in candidates:
        c["match"] = match_track(query, c, album_hint, duration_hint)
    return sorted(candidates, key=lambda c: (
        status_rank[c["match"]["status"]], -c["match"]["score"], c.get("matched_filter") == "videos",
    ))


def ambiguity_note(ranked: list[dict[str, Any]]) -> str | None:
    """If several distinct candidates match as well as the chosen one but
    differ in length, they're probably different recordings/versions -- say
    so, since search order (the tie-breaker) isn't stable between runs."""
    if not ranked or ranked[0]["match"]["status"] == "mismatch":
        return None
    best = ranked[0]
    peers = [c for c in ranked if c["match"]["status"] == best["match"]["status"]
             and c["match"]["score"] == best["match"]["score"]]
    durations = {c["videoId"]: c.get("duration_seconds") for c in peers if c.get("duration_seconds")}
    if len(durations) < 2 or max(durations.values()) - min(durations.values()) <= DURATION_TOLERANCE_SECONDS:
        return None
    alts = ", ".join(f"{_mmss(c.get('duration_seconds'))} {c['videoId']} ({c.get('album') or c.get('matched_filter')})"
                     for c in peers[:5])
    return f"{len(peers)} equally good versions differ in length: {alts}; pin one with a videoId"


def _mmss(seconds: int | None) -> str:
    m, s = divmod(int(seconds or 0), 60)
    return f"{m}:{s:02d}"
