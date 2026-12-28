# ytmusicapi reference (as used by this skill)

Docs: https://ytmusicapi.readthedocs.io/ · Repo: https://github.com/sigma67/ytmusicapi

## Install

Install into a dedicated venv rather than system Python (Homebrew Python enforces PEP 668, an
externally-managed environment). Use **Python 3.13 or older**: the optional audio layer pins
`essentia-tensorflow`, which has no wheels for 3.14.

Recommended, with [uv](https://docs.astral.sh/uv/) (it fetches 3.13 if the machine lacks it):

```bash
uv venv --python 3.13 ~/.local/share/yt-music-playlist/venv
uv pip install --python ~/.local/share/yt-music-playlist/venv/bin/python -r requirements.txt
```

`uv venv` creates a venv **without pip**, so install with `uv pip install --python <venv python>`
as above, not `venv/bin/pip` (or create it with `uv venv --seed` to include pip). Without uv:

```bash
python3.13 -m venv ~/.local/share/yt-music-playlist/venv
~/.local/share/yt-music-playlist/venv/bin/pip install -r requirements.txt
```

python.org builds of Python ship without a CA bundle; the audio layer's model downloads verify
against `certifi` (installed with `requirements-audio.txt`) for that reason, unless
`SSL_CERT_FILE`/`SSL_CERT_DIR` point elsewhere.

Run every script through that venv's python, e.g.:

```bash
~/.local/share/yt-music-playlist/venv/bin/python3 scripts/build_playlist.py --dry-run --plan plan.json
```

This venv, the auth below and the lyrics cache (`vocal-detection.md`) are shared by every skill
built on top of this one (auth is account-level, not specific to any one playlist protocol).
No-reuse tracking is opt-in and per-consumer when used; see `exclude-lists.md`.

### Environment variables

| Variable | Default | What it does |
|---|---|---|
| `YTM_STATE_DIR` | `~/.local/share/yt-music-playlist` | Disposable per-machine state: auth files, `catalog-cache.json`, audio `models/` and `audio-tmp/`. |
| `YTM_DATA_DIR` | `<data root>/yt-music-playlist`, else `$YTM_STATE_DIR` | Durable data: `lyrics-cache.json`, `audio-features.json`, `audio-embeddings.json`, `voice-verdicts.json`. |
| `YTM_DATA_ROOT` | discovered | The private data repo's root (`data-repo.md`). |
| `YTM_DATA_REPO_NAME` | `personal-playlist-data` | The data repo directory name discovery looks for. |
| `YTM_PY` | `~/.local/share/yt-music-playlist/venv/bin/python3` | The python consuming skills run scripts with. |
| `YTM_READ_AUTH` | unset | `browser` makes reads use the browser auth file too. A temporary debugging hatch; normally unneeded. |
| `YTM_GOOGLE_OAUTH_JSON` | unset | Data API credentials as JSON (cloud); else `$YTM_STATE_DIR/google-oauth.json`. |
| `YTM_WRITER` | `dataapi` | Playlist write backend: `dataapi`, or `browser` (browser cookies, no quota; local fallback for bulk writes). |
| `YTM_QUOTA_WARN_UNITS` | `5000` | Warn before a write estimated to cost more Data API units than this. |

## Reads need no login

Every read (search, artist and album catalog, watch playlists, lyrics, `get_song`, and
`get_playlist` on public or unlisted playlists) goes through an **unauthenticated**
`YTMusic()` client (`ytm.get_reader()`). So `search_tracks.py`, `analyze_tracks.py`, `--show`,
`--check-availability` and every `--dry-run` (including a `--sync` dry-run's edit list) work
without any credentials. Two things unauthenticated reads lack: `setVideoId` (it comes back
`None`) and the account's own playlists (`get_library_playlists`), so live edits and
`--list-playlists` go through the writer (`ytm.get_writer()`, the Data API by default).

## Writes (YouTube Data API)

`youtube_api.DataApiWriter`, over `https://www.googleapis.com/youtube/v3`:

- `playlists.insert` (create; `status.privacyStatus` `unlisted`), `playlistItems.insert`
  (one per track; optional `snippet.position`), `playlistItems.delete` (by playlistItem
  `id`, the Data API's equivalent of `setVideoId`), `playlistItems.update` (move; resends
  `playlistId` and `resourceId`), `playlistItems.list` and `playlists.list(mine=true)`
  (50 per page), `channels.list(mine=true)` (setup check).
- Inserts run one at a time; a transient 409 or 5xx is retried twice with backoff. Rapid
  inserts are reported to land out of order occasionally, so a create re-reads the playlist
  and repairs the order with moves.
- Lists lag writes: measured live, a read right after a write always missed it, then was
  right within about 0.5–2 s, sometimes flipping back once. So the check re-reads every 2 s
  for up to 10 s, and repairs only when repeated reads agree on a wrong order.
- `--sync` computes the fewest edits (`scripts/sync_ops.py`: keep a longest common
  subsequence, move misplaced copies, delete the rest, insert what's missing) and verifies
  afterwards. `--full-replace` adds every track again, then removes the old ones.
- Every live run prints `Data API units used: N (~M% of 10,000/day)`. No method deletes a
  playlist: delete throwaways by hand in YouTube Music.
- Data API playlists are ordinary `PL…` playlists, the same objects ytmusicapi created, so
  they show in YouTube Music's library and play there.

A **private** playlist can't be read at all this way: `--show`, `--sync`, `--finalize` and
`--check-availability` on one stop with "can't read playlist … without logging in". Keep the
skill's playlists unlisted (the default `privacy_status`); locally, `YTM_READ_AUTH=browser`
reads a private one.

## Google OAuth for playlist writes

Playlist writes go through the official **YouTube Data API v3** (`scripts/youtube_api.py`)
with an OAuth refresh token for your real account, scoped to YouTube only
(`https://www.googleapis.com/auth/youtube`: it can manage that account's playlists, videos,
comments and subscriptions, but not Gmail, Drive or anything else). ytmusicapi's own OAuth has
returned HTTP 400 since 2025-08 and won't be fixed.

One-time setup, on a machine with a browser:

1. **Project.** In https://console.cloud.google.com/ create a project (e.g.
   `ytm-playlists`), then *APIs & Services → Library → YouTube Data API v3 → Enable*.
2. **Consent screen.** *Google Auth Platform → Branding*: app name (e.g. `ytm-playlists`),
   your email as support and developer contact. *Audience*: **External**; add your own Google
   account under *Test users*; then **Publish app** (status "In production"). Don't submit for
   verification. If the console offers a "Personal mode", that also works and skips the
   unverified-app warning.
   - **Why publish:** an External app left in *Testing* issues refresh tokens that expire
     after **7 days**, which would mean re-consenting and updating the cloud env var weekly. A
     published, unverified app shows one "Google hasn't verified this app" warning at consent
     (*Advanced → Go to ytm-playlists (unsafe)*), then its token lasts until revoked or unused
     for 6 months.
3. **Client.** *Clients → Create client → Desktop app*; download the JSON
   (`client_secret_….json`). Keep it out of every repo.
4. **Consent.** Install the setup-only dependency, then run the consent. It opens a browser;
   sign in to the account that has YouTube Music, and if asked to choose a channel (brand
   accounts), pick the one YouTube Music uses:

   ```bash
   PY=~/.local/share/yt-music-playlist/venv/bin/python3
   uv pip install --python $PY -r requirements.txt -r requirements-setup.txt   # or: $PY -m pip install ...
   $PY scripts/setup_auth.py --google ~/Downloads/client_secret_XXXX.json
   ```

   It saves `~/.local/share/yt-music-playlist/google-oauth.json` (mode 0600) and prints the
   channel title. `--verify-google` re-checks it later (2 units). Creating playlists needs
   the account to have a YouTube channel; the check says so if it doesn't.
5. **Cloud.** `$PY scripts/setup_auth.py --print-env` prints one
   `YTM_GOOGLE_OAUTH_JSON=…` line for a cloud environment's environment variables (see
   `cloud.md`). It's a credential: paste it only into a personal environment.

Credentials are read from `$YTM_GOOGLE_OAUTH_JSON` first, then `google-oauth.json`.

- **Revoking:** https://myaccount.google.com/permissions → the app → *Remove access*. That
  kills the refresh token without signing anything out. Then redo step 4 (and 5).
- **`invalid_grant` / "refresh token rejected":** the token was revoked, went 6 months unused,
  or the app is still in Testing (7-day tokens). Publish the app if needed, then redo step 4
  (and 5).
- **`quotaExceeded`:** the project's 10,000 units for the day are spent; they reset at
  midnight Pacific time.

### Quota

10,000 units/day per project. Reads go through unauthenticated ytmusicapi and cost nothing
here. Each write is a separate 50-unit call (no batch insert); list calls cost 1 per page.

| Operation | Units |
|---|---|
| `--list-playlists` | 1 per 50 playlists |
| create, 15 tracks (1 playlist + 15 inserts + 1–2 verify lists) | ~802 |
| create, 100 tracks | ~5,051 |
| create, 195 tracks (about the most in one day) | ~9,801 |
| sync, diff-based, k tracks changed | ~100·k + 50 per move + 2–3 (≈ 400–500 for k = 4) |
| sync, `--full-replace` (15 → 15) | ~1,502 |
| finalize, add-exclude, dry-runs, search, lyrics, `--show` | 0 |
| prune-unavailable | 50 per removed track |

A typical session (create, two syncs, finalize) is ~1,700–2,000 units.

**Playlists of more than about 195 tracks** take multiple days, at 50 units per track. Tell the
user before curating one, and ask whether they'd rather build it in one go with browser cookies
("Browser-cookie writes" below; on their own computer only). A dry-run prints the cost and says so
too. To build one over multiple days:

1. Dry-run until there are no blocking issues, and check any approximate matches.
2. Create it, ideally right after midnight Pacific with nothing else written that day. It pins
   every track in the plan, so later days use the same ones, and prints the playlist's id. It stops
   with `quotaExceeded`, keeping the tracks added so far.
3. Each following day, run `--sync PLAYLIST_ID` with the same plan. It adds only what's missing,
   so it's safe to repeat. Never create it again, and don't use `--full-replace`, which would
   spend the quota adding tracks again.
4. When a sync finishes without an error, the playlist is complete.

The quota is shared by everything written that day, so other playlists' creates and syncs wait
too. To leave some for them, cut the plan short that day and add the rest later.

## Browser-cookie writes

**On the user's own computer only.** Never put `browser.json` in a cloud environment: it's a session
cookie for the whole Google account.

`YTM_WRITER=browser` writes the way the YouTube Music website does, not through the Data API, so it
uses none of the daily quota. Keep the Data API for everyday writes, and use this for a playlist too
big for one day's quota:

```bash
YTM_WRITER=browser python3 build_playlist.py --plan plan.json
```

- All tracks are added in one request. That's only been used for session-length playlists, and
  YouTube may have limits of its own, so check a big one with `--show`: this writer doesn't verify
  the result itself.
- `--sync` adds every track again, then removes the old ones, instead of changing only what differs.
  If it stops halfway, the playlist may hold both; run it again.
- To finish a playlist that ran out of quota partway, `--sync` it once with `YTM_WRITER=browser`.

### Setting up the cookies

`ytmusicapi.setup(filepath=...)` (wrapped by `scripts/setup_auth.py`) prompts the user to
paste request headers copied from music.youtube.com in the browser and writes them to a JSON
file. Steps (also printed by `setup_auth.py`):

1. Open music.youtube.com, logged in.
2. DevTools -> Network tab -> filter for `/browse` requests.
3. Click a POST request with status 200.
4. Copy the request headers (Firefox: right-click -> Copy -> Copy Request Headers; Chrome/Edge:
   right-click -> Copy -> Copy as fetch (Node.js)).
5. Paste when prompted, or save them to a text file and pass `--headers-file PATH`. Chrome's
   fetch copy works only through `--headers-file`, which converts it to the header lines
   ytmusicapi expects.

The resulting file (`~/.local/share/yt-music-playlist/browser.json`) contains session cookies
— never commit it. It can go stale (session expiry); `setup_auth.py` verifies it with a live
search call and offers `--force` to redo the capture.

```python
from ytmusicapi import YTMusic
yt = YTMusic("~/.local/share/yt-music-playlist/browser.json")
```

## Calls this skill uses

- `search(query, filter="songs", limit=N)` -> list of dicts with `videoId`, `title`,
  `artists` (list of `{name, id}`), `album`, `duration` (str), `duration_seconds` (int).
  **Returns a full page (~20) whatever `limit` says, and the order shuffles between
  identical calls.** See "Track resolution" below for how this skill copes.
- `search(name, filter="artists")`, `get_artist(channelId)`, `get_artist_albums(browseId,
  params)` and `get_album(browseId)` -> an artist's releases and their tracklists (each track
  has `videoId`, `title`, `artists`, `duration_seconds`). The resolver's catalog fallback.
- `get_watch_playlist(videoId=..., limit=1)` -> `tracks[0]` has the video's `title`,
  `artists`, `album`, `length` and `videoType` (`MUSIC_VIDEO_TYPE_ATV` = a song). Used to
  look up a pinned videoId; `get_song(videoId)["videoDetails"]` (`title`, `author`,
  `lengthSeconds`, no album) is the fallback when that comes back without the id.
The write calls below are used only by the `YTM_WRITER=browser` fallback (`ytm.BrowserWriter`).

- `create_playlist(title, description, privacy_status="UNLISTED", video_ids=None)` -> returns
  the new `playlistId`. `privacy_status` is one of `PUBLIC` / `PRIVATE` / `UNLISTED`.
- `add_playlist_items(playlistId, videoIds, duplicates=True)` -> adds items in the given list
  order, so phase ordering (Build -> Peak -> Wind-down) is preserved in the playlist. **Can
  transiently return HTTP 409 Conflict immediately after `create_playlist`** — confirmed by
  live testing, not documented behavior. `BrowserWriter.add_all` retries up to 3 times with
  backoff.
- `remove_playlist_items(playlistId, videos)` -> each item needs **both** `videoId` and
  `setVideoId`. `setVideoId` is only available from `get_playlist()` (search results don't have
  it) — fetch the live playlist first if you need to remove specific items.
- **Reordering.** `edit_playlist(playlistId, moveItem=(setVideoId, before_setVideoId))` moves
  one item (confirmed live, 2026-12-15), but the scripts don't use it with the browser writer. Don't hand-edit a playlist through any
  of these calls: put known videoIds in the plan and `--sync` instead, so the phase,
  diversity, lyrics and boundary checks still run.
- `get_playlist(playlistId, limit=None)` -> dict including a `tracks` list (each with
  `videoId`, `title`, `artists`, `duration_seconds`, `isAvailable`, and `setVideoId` only when
  authenticated); used to read excluded playlists and, via `--show`/`--sync`, a live playlist.
- `get_library_playlists(limit=None)` -> list of `{playlistId, title, count, ...}` (browser
  writer only; the Data API's `playlists.list(mine=true)` replaces it for `--list-playlists`).
- `delete_playlist(playlistId)` -> permanently deletes a playlist. Not used by any script
  command (no destructive playlist-deletion feature exists here); only ever called ad hoc to
  clean up a throwaway test playlist during development.


## Unavailable tracks

A playlist track can become unplayable when it's removed, region-blocked or taken down.
`get_playlist()` marks these with `isAvailable: False`, and `--show` labels them
`UNAVAILABLE`.

- `--check-availability [IDS]` reports unavailable tracks. With no ids and a `--protocol`, it
  checks the protocol's `candidate_playlists` (see `protocol-config.md`; labelled as prune
  targets) plus the exclude-list's finished playlists (labelled "needs replacement").
- `--prune-unavailable [IDS]` removes them, and honors `--dry-run`. With no ids it prunes only
  the protocol's `candidate_playlists`, never finished playlists.
- **Removals take several seconds to appear.** A `get_playlist()` straight after
  `remove_playlist_items()` can still list the removed track (confirmed live).


## Track resolution

The search's top hit is often the wrong track, and which hit comes first changes between runs.
Observed in one session: "Max Cooper - Four Tones Reflected" top-hit "Four Tone Reflections"
(the right track was second); "Penguin Cafe Orchestra - Perpetuum Mobile" top-hit "Southern
Jukebox Music" on one run and not the next; "Max Cooper - Let There Be" isn't in the top 20
songs at all, only on its album; "Zoe Keating - Lost" top-hit a Dermot Kennedy song.

So `ytm.resolve_entry()` (used by every script) never trusts rank:

1. **Score every candidate** against the query with `scripts/match.py`. Artist and title are
   compared after folding accents and case (Zoë = Zoe), dropping a leading "The", and
   stripping descriptors such as "(2008 Digital Remaster)", "(feat. X)" or "- Official
   Video". Version words in a suffix ("Live", "Remix", "Edit", "Version", ...) must agree with
   the query. The query artist may be any credited artist (a secondary credit gets a note).
   A query padded with album words ("Title Album") also matches.
   - A query without " - " ("Max Cooper The Missing Piece", "Algal Bloom Break Interval
     Music") matches when the result's title and one of its artists both occur in it as whole
     words. Leftover words that aren't its artist, album or version words make it `close`
     ("Wolfgang Voigt Gas Pop 1" for Gas's "Pop 1"). Without an artist, such a query must be
     exactly the title.
   - Titles that differ only in a number ("Thunderstorm Piano IV" vs "II", "Autumn Music 2"
     vs "1") are a mismatch however similar; arabic and roman numbers compare by value.
   - "(1 Hour)", "10 Hours", "Loop" mark a long-form variant, like "Live" or "Edit".
   - A result title's movement number ("III. Break") or composer prefix naming its artist
     ("Richter: Autumn 1" by Max Richter) is optional in the query.
2. **Escalate until one verifiably matches:** the ~20 `songs` results, then the artist's whole
   catalog (album and single tracklists), then `videos` results. For a query without " - ",
   "the artist" is any `songs` result's artist whose name the query contains. The catalog crawl is a few
   seconds the first time for a big catalog. Release lists are cached for a week and
   tracklists indefinitely in `~/.local/share/yt-music-playlist/catalog-cache.json`. Delete
   that file to force a refresh.
3. **Return a verdict:** `ok`, `close` (fuzzy title or artist, ratio >= 0.9, or a dash-less
   query's unexplained words; advisory),
   `mismatch` (blocking in `build_playlist.py`; the best wrong candidate is still shown), or
   `pinned`. When equally good matches differ in length (e.g. a 5:11 and a 4:39 "Southern
   Jukebox Music"), the pick is arbitrary, so a note says so.

Plan entries can pin or steer resolution (plain strings still work):

```json
"tracks": [
  "Max Cooper - Hope",
  "ZGnWdL09Buk",
  {"query": "Max Cooper - Four Tones Reflected", "videoId": "DUsUQCrXYYY"},
  {"query": "Max Cooper - Pulse At The Centre Of Being", "album": "Unspoken Words"},
  {"query": "Penguin Cafe Orchestra - Southern Jukebox Music", "duration": "4:39"}
]
```

- `videoId` pins the exact track, as does a bare 11-character videoId string. It is looked up,
  not searched, so it's deterministic. (A one-word 11-letter query such as "Thunderbird" would
  be read as an id; write it as `{"query": "Thunderbird"}`.) The
  query is still checked, and any disagreement is reported as a note rather than a block.
  A pinned track that is a *mismatch* for its query gets a loud, non-blocking "PINNED TRACK
  DOESN'T MATCH ITS QUERY" advisory: usually the query was edited and the stale videoId kept.
  Pinning is how to **accept a mismatch on purpose**, e.g. a track that YouTube Music only
  has under a different title.
- `album` and `duration` (`"m:ss"` or seconds; +/-10s) are hints. A candidate that misses one
  is a mismatch, and the duration hint breaks ties between versions.
- `build_playlist.py` writes `{"query", "videoId"}` pins back into the plan file: every dry-run
  pins its verified (`ok`) tracks, so the live run uses exactly what was checked, and a
  successful create or sync also pins approximate (`close`) ones it used. Mismatched entries
  are never auto-pinned. `--no-pin` leaves the plan file untouched (`--pin` is accepted as a
  no-op for old commands).

To choose a track by hand, use `scripts/search_tracks.py -n 5 "Artist - Title"`. It lists
ranked candidates, each with its verdict and videoId. `--deep` always includes the catalog,
listing every release that carries the title, and `--album`/`--duration` apply hints. It exits
2 if a query has no matching track.

Some titles simply aren't on YouTube Music (e.g. several Zoë Keating tracks). Then every
candidate is a mismatch, and the fix is a different track, not a pin.

## Notes

- `duration_seconds` is the source of truth for timeline math, not the human-readable `duration`.
