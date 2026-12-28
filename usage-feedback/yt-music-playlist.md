# yt-music-playlist: usage feedback

Open feedback first. When a PR fixes an entry, it replaces the entry with a one-line pointer
under **Resolved**; the full text stays in git history.

From building a 146-track playlist out of a radio show's online archive, in a cloud session
(2026-12-28). It worked; these are what slowed it down or had to be done outside the skill.

- **Plan lookups run one at a time, with no progress shown.** Dry-running 146 bare videoIds took
  1m43s, over a tool call's default 2-minute limit with anything else in the command, and printed
  nothing until the end when redirected to a file. The live create then repeats every lookup.
  Look pinned videoIds up in parallel (`analyze_tracks.py --library` already does, with 6
  workers), flush output, and print a count as it goes.
- **There's no route from a published track list to videoIds.** Classical listings give composer,
  work, performers and album, with no "Artist - Title" to query, and each work is several
  tracks. A throwaway script did it album first: search albums by album title plus main
  performer, then match the work against that album's tracks by catalogue number (BWV, RV, ...),
  key and opus number, rejecting conflicts. It found the album for 527 of 1,028 works and
  confirmed tracks for 186 of those, mostly rejecting the rest because the album was a different
  recording or volume. An album-first resolver would help any "make a playlist from this list".
- **Nothing covers playlists too big for one day's quota.** The quota table stops at 15 tracks. At
  50 units an insert, a day's 10,000 units add at most about 195 tracks. Say so up front, and say
  how to build a longer one over several days.
- **`cloud.md` doesn't cover web research.** The documented allowlist blocks every ordinary site,
  so each source needs an approval (and a second one here, because `www.` redirected to the bare
  domain). The web-fetch agent obeys the same allowlist; WebSearch works without it. Opening the
  environment fully would let code send `YTM_GOOGLE_OAUTH_JSON` anywhere. Consider documenting a
  second environment with open access and no token or data repo, used by a helper session that
  reports plain text back (not tried yet).

## Resolved

- Plans resolved every entry by search and took the top hit, often the wrong track: wrong picks,
  pop-song hits, colliding or short artist names, tracks resolving to each other (2026-12-03,
  2026-12-15): #20, #21. A live re-check on 2026-12-28 found all 6 queries tested now resolve to
  the right track.
- The same query resolved to different tracks on different runs, so a clean dry-run didn't
  guarantee the live run (2026-12-03, 2026-12-15): #22 (dry-runs pin videoIds).
- Bare videoIds in plans were treated as search queries; editing by videoId skipped
  `build_playlist.py`'s checks (2026-12-03, 2026-12-15): #22.
- `analyze_tracks.py` misread videoIds starting with `-` as options (2026-12-03): #18, #20.
- Searchability, not fit, decided which candidates made the playlist (2026-12-15): #20-#22
  (verified search, and videoIds from analysis go straight into plans).
