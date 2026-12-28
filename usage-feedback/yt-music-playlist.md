# yt-music-playlist: usage feedback

Open feedback first. When a PR fixes an entry, it replaces the entry with a one-line pointer
under **Resolved**; the full text stays in git history.

No open feedback.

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
- Plan lookups ran one at a time with no progress shown (2026-12-28): #41.
- Nothing covered playlists too big for one day's quota (2026-12-28): #42.
- No route from a published list of works and albums to videoIds (2026-12-28): #43, #44
  (`resolve_works.py`).
- Web research was blocked in the `playlists` cloud environment (2026-12-28): #47 (a helper session
  in a separate `research` environment, tried on a real playlist).
