# yt-music-playlist: usage feedback

Inconsistent search resolution is the recurring problem: it has come up in every
ketamine-infusion-playlist session that used this engine. `build_playlist.py` resolves each
plan entry with `ytm.resolve_track()`, which takes the first hit of a `limit=1` search and
never checks that hit against the query's artist or title.

## Plans resolve every entry by search, and the top hit is often wrong (2026-12-03)

- **A bare videoId in a plan is treated as a search query.** `analyze_tracks.py` accepts
  videoIds, so it's natural to copy them into the plan. In `build_playlist.py` the id
  `ZGnWdL09Buk` (a forest field recording) resolved to an unrelated K-pop track with vocals.
  The dry-run's vocal check caught it, but only by luck of that track having lyrics. Accept
  videoIds in plans the way `analyze_tracks.py` does, or reject them.
- **"Artist - Title" queries copied exactly from search results still resolve to other
  tracks.** Seen in one session:
  - `Max Cooper - Pulse At The Centre Of Being` → "Repetition (feat. James Yorkston)" (vocals);
    the bare title `Pulse At The Centre Of Being` resolves correctly.
  - `Max Richter - Richter: Autumn 1 (2022)` → "Elena & Lila"; `Max Richter - Autumn 1` works.
  - `Fireplace Studio - Calm Campfires Sounds` → "Burning Campfires Sound".
  - `Angèle Dubeau - Autumn Music 2` → "The Journey, not the Destination".

  Each needed another search-and-dry-run round. A dry-run warning when the resolved title
  shares little with the query's title would catch these without a human reading every row.
- **The same query resolves to different tracks on different runs.** In back-to-back sync
  dry-runs, `Max Cooper - The Missing Piece` resolved once to "Perpetual Motion (Edit)" and then
  correctly, and `Crackling Flame Sound` resolved once to an hour-long track (making the
  Wind-down 67:57). A plan that dry-ran clean can therefore sync different tracks. Pinning
  each query's resolved videoId from the dry-run, and having the live run reuse it, would make
  the dry-run trustworthy.
  Dropping the dash only made it less frequent: `Max Cooper The Missing Piece` was right in
  13 of 13 direct tries but still came back as "Perpetual Motion (Edit)" in a later dry-run.
  One live sync was blocked (no change made) because a wrong hit pushed a track past the 50:00
  boundary. The working routine was dry-run, sync only when every row is right, then
  `--show` to check, which is what pinned videoIds would make unnecessary.
- **Near-identical artist names collide.** `Algal Bloom III. Break` resolved to "Algae Bloom -
  Red Tide" (psy-trance) 8 of 8 times; adding the release name (`Algal Bloom Break Interval
  Music`) fixed it.
- **Short artist names lose to pop hits.** `Gas - Pop 1` and `GAS - Pop 1 (Remastered)` resolve
  to Lady Gaga; only `Wolfgang Voigt Gas Pop 1` (artist's real name) finds it.
- **`analyze_tracks.py` misreads videoIds that start with `-`** (e.g. `-X4JPBx0Ez0`) as options
  and exits with "unrecognized arguments". Passing `--` before the tracks works around it;
  the help text doesn't mention this.

## More of the same, from the "Thunderstorm II" session (2026-12-15)

Each query below was run through `ytm.resolve_track()` 4-6 times in a row.

- **A query that resolves correctly in direct calls can still go wrong in a dry-run.**
  `Penrose Tiling` resolved to Max Cooper's "Penrose Tiling" 6 of 6 times when called
  directly, then to "Origins (Live at the Acropolis)" in the next dry-run.
  - `Max Cooper - Penrose Tiling` resolved to "Perpetual Motion" 6 of 6 times.
  - Adding the album name (`Max Cooper Penrose Tiling Unspoken Words`) fixed it.
- **The same query alternates between the right track and an unrelated pop song.**
  `Rainfall Keys - Thunderstorm Piano IV` returned the right track or The Cranberries' "Zombie".
- **Some queries never return the right track, even when copied exactly from a search
  result:**
  - `Springy Sensations - Rain and Thunder (Piano Music)` → Cardi B, "WAP".
  - `Rainfall Keys - Thunderstorm Piano II` → Toto, "Africa".
  - `Echo Collective - From Last Night's Rain` → "Harmonic Rain Slumber Echo" by another artist.
  - `Thunderstorm Essence - Rolling Thunder Ambient` → an hour-long track by another artist.
- **Two of an artist's tracks resolve to each other.** `Tibetan Eclipse - Thunderstorm Rhythm`
  returns that artist's "Thunder Bliss" every time, and `Tibetan Eclipse Thunder Bliss` returns
  "Thunderstorm Rhythm". The plan relied on that swap to get "Thunder Bliss" in.
- **Searchability, not fit, decided the playlist.** About half of the thunder-and-rain
  candidates picked out by audio analysis were dropped because no form of their query
  resolved reliably. Generic nature-sound and "sleep music" titles fail most often.
- **What the session ended up doing:** calling `resolve_track()` 4-6 times per query before
  putting it in a plan, then running the dry-run twice to check both runs matched. That
  roughly doubled the session's length.

Fixes to consider, in addition to accepting or pinning videoIds (suggested above):

- Search more than one result and pick the hit whose artist and title best match the
  query's. A wrong pick would then fail loudly instead of silently returning another track.

## Editing by videoId works, and avoids search entirely (2026-12-15)

The tracks dropped for unreliable search were put into "Ketamine — Thunderstorm II" by calling
ytmusicapi directly, with no search involved:

- `get_playlist()` gave each existing item's `setVideoId`.
- `remove_playlist_items()` removed items by `videoId` + `setVideoId`.
- `add_playlist_items(playlist_id, [videoId, ...])` appended the new tracks; its
  `playlistEditResults` return their `setVideoId`s.
- `edit_playlist(playlist_id, moveItem=(setVideoId, before_setVideoId))` moved each new
  track into place.

`--show` confirmed the result. Timing and transitions were checked with
`analyze_tracks.py --plan` on a plan of bare videoIds, which it already accepts.
`build_playlist.py` couldn't take that plan, so the edit skipped its checks: phase-target and
diversity checks, the lyrics lookup, and the 50:00 start rule.

So the engine needs no search at all once a track's videoId is known. If `build_playlist.py`
accepted videoIds in plans (resolving them with `get_song()`, the way `analyze_tracks.py`
does), `--dry-run`, create and `--sync` would all keep their checks for these tracks. The
unreliable search would then matter only while auditioning candidates.
