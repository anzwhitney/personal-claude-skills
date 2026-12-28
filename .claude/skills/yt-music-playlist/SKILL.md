---
name: yt-music-playlist
description: Generic engine for building and editing a YouTube Music playlist from curated "Artist - Title" track queries via ytmusicapi. Handles auth, track search/resolution, timeline validation, playlist create/show/sync, optional vocal/lyrics filtering, and optional audio-content analysis (energy, mood/style, voice presence, loudness/tempo/key transitions, sound-alike ranking). Use this directly for a plain "make me a YouTube Music playlist" request, or as the shared foundation another skill invokes with its own `--protocol` config (segment timing, artist-diversity caps, vocal policy) for a more specific playlist format — see ketamine-infusion-playlist for an example consumer. Not for playing music or browsing an existing library — only for building/editing playlists.
---

Build a YouTube Music playlist from a curated list of "Artist - Title" queries, resolving each
to a real track via `ytmusicapi`, validating the result, and creating (or editing) the playlist
once approved. This skill does not choose tracks — that's the curation step, done by Claude (or
a consuming skill) before handing a plan to `scripts/build_playlist.py`.

All scripts run via the dedicated venv's python:
`~/.local/share/yt-music-playlist/venv/bin/python3 scripts/<script>.py`. If that venv doesn't
exist yet, create it with Python 3.13 or older and install `requirements.txt` first (see
`references/ytmusicapi-guide.md` "Install": `uv venv --python 3.13` has no pip, so install with
`uv pip install --python`). Auth and the lyrics cache are shared across every consumer
of this skill.

Personal data (plans, exclude lists, voice verdicts, audio caches) lives in the user's private
data repo when it's present, never in the skills repo: see `references/data-repo.md`. Plan files
go in `ytm.plans_dir()` (`<data repo>/yt-music-playlist/plans/<YYYY-MM-DD>-<slug>.json`, or
`/tmp` without a data repo); print it with
`PYTHONPATH=scripts python3 -c 'import ytm; print(ytm.plans_dir())'`.

## Optional audio analysis

When the request depends on how tracks actually *sound*, use `scripts/analyze_tracks.py`. That
covers energy or mood, "tracks like X", smooth transitions, and no vocals of any kind (not just
no lyrics). It downloads each track's audio, analyzes it, caches the features by videoId and
deletes the audio.

It needs `requirements-audio.txt` installed in the venv. Skip it for plain metadata-driven
requests: uncached tracks cost ~15-30s each.

- `analyze_tracks.py "Artist - Title" ...` prints a compact per-track table: voice%, arousal,
  relaxed, loudness, start>end level, bpm, Camelot key, top styles.
- `--similar-to "Artist - Title" CANDIDATES...` ranks candidates by how alike they sound.
- `--plan plan.json --transitions` reports loudness, energy, tempo and key changes at each join.
- `--library [--protocol P]` lists tracks that are already fully analysed and not used yet. In a
  cloud session start there: YouTube usually blocks full downloads, so new tracks only get a
  30-second preview analysis.
- Tracks that could only be previewed are queued for full analysis at home. `--queue TRACK...`
  queues others ahead of time (`references/audio-analysis.md`, "The home queue").
- The voice score is unreliable (texture reads as voice). After the user listens to a flagged
  track, record their verdict with `--mark-voice salient|ok TRACK...`; it overrides the score
  in every later dry-run.

A protocol can also enforce this in the dry-run via `audio_policy` (advisory warnings only).
See `references/audio-analysis.md` for features, caveats and the schema.

## Optional protocol config

A specific playlist format (fixed segment timing, artist-diversity caps, an instrumental-only
rule, etc.) is expressed as a `--protocol PATH` JSON config, not code — see
`references/protocol-config.md` for the full schema. Without `--protocol`, this skill builds
an unconstrained flat playlist: any phase names, no timing/diversity checks, vocal detection
off. A consuming skill (e.g. ketamine-infusion-playlist) supplies its own protocol file and
invokes this skill's `build_playlist.py` with it.

## Workflow

1. **Preflight.** Run `bash scripts/cloud/preflight.sh` first. It builds the venv if needed
   (Python 3.10-3.13; can take minutes, so say so), pulls the data repo, and prints a status
   line per item (`references/cloud.md` explains each). In a cloud session
   (`CLAUDE_CODE_REMOTE=true`) never attempt interactive auth: on credentials MISSING or
   INVALID, or a host BLOCKED, stop before writing and point the user to `references/cloud.md`;
   with `data root MISSING-IN-CLOUD`, curate and dry-run only. Searching, auditioning and dry-runs need **no login**. Creating or editing a playlist goes
   through the YouTube Data API: before the first live write of a session, run
   `scripts/setup_auth.py --verify-google` (2 quota units). If it reports no credentials, the
   user runs the one-time setup in `references/ytmusicapi-guide.md`, "Google OAuth for
   playlist writes" (it needs a browser: `setup_auth.py --google CLIENT_SECRET.json`).

   **Save to the data repo** with `scripts/datarepo.sh save "<what changed>"` after each live
   create or sync, `--finalize`, exclude-list edits, `--mark-voice`, and analysis runs that grew
   the caches (dry-run pins: once at the end of the turn). It commits and pushes straight to the
   data repo's main branch; it's a no-op without a data repo. Exit 3 means a conflicting change
   elsewhere: tell the user, never force it.

2. **Curate.** Propose candidate tracks (as "Artist - Title" strings), honoring whatever
   protocol is in play (if any) plus the user's stated preferences. Use the exact artist and
   title ("Artist - Title"; "Artist Title Album" without the dash also verifies, if the dashed
   form keeps resolving wrongly): resolution is verified against them (see "Track resolution" in
   `references/ytmusicapi-guide.md`). To audition versions, run
   `scripts/search_tracks.py -n 5 "Artist - Title"`. It ranks candidates by match and gives
   each a verdict and videoId; add `--deep` to list every release carrying the title. Pin the
   one you mean as `{"query": "Artist - Title", "videoId": "..."}` in the plan. Write the
   plan to a JSON file in the plans dir (above), written `plan.json` below. If the request involves how tracks sound, check
   candidates with `scripts/analyze_tracks.py` (above) before committing them to the plan.

   To work from a published list of works and albums with no "Artist - Title" (a classical
   station's log, a concert programme), save it as JSON and run
   `scripts/resolve_works.py works.json --out resolved.json`. It finds each album, then the
   work's tracks on it by catalogue number, opus and key (`--help` has the input format). Look at
   anything marked `check` before using it, and expect a good share of a long list not to resolve.

   The plan format:

   ```json
   {
     "title": "My Playlist — <today's date>",
     "phases": [
       {"name": "Segment 1", "tracks": [
         "Artist - Title",
         {"query": "Artist - Title", "videoId": "DUsUQCrXYYY"},
         {"query": "Artist - Title", "album": "Album", "duration": "4:39"}
       ]}
     ],
     "vocal_ok": ["Artist - Title"]
   }
   ```

   A protocol-less playlist can use a single unnamed segment, e.g. `{"name": "Tracks", "tracks": [...]}`.
   A track entry is a plain string, a bare videoId (e.g. one `analyze_tracks.py` showed; looked
   up, not searched), or an object that pins a `videoId` or adds `album` and `duration` hints. `vocal_ok` is optional — a list of queries (or videoIds) to manually
   clear if the vocal policy (if any) flags a verified false positive.

3. **Dry-run.** Run `scripts/build_playlist.py [--protocol PATH] --plan plan.json
   --dry-run`. It resolves every track, checks the result against its query and flags any
   protocol violations (timing, diversity, vocals). It then prints a full timeline with
   cumulative start times and each track's videoId. Nothing is created yet. A **MISMATCH**
   (the resolved artist or title isn't what the query asked for) is blocking. Fix the query,
   pick the right candidate from the issue or `search_tracks.py` and pin its `videoId`, or
   pin a track deliberately to accept it. "approximate match" and "resolution note" lines
   (e.g. equally good versions of different lengths) are advisory: read them, and pin when
   the version matters.

   The dry-run also **rewrites the plan file**, pinning each verified track as
   `{"query", "videoId"}`, so the live create or sync uses exactly the tracks it checked
   (`--no-pin` leaves the file alone). Approximate matches aren't pinned: check them, then pin
   the right `videoId` yourself. When you change a pinned entry's `query`, delete its `videoId`
   too, or the old track stays (flagged as "PINNED TRACK DOESN'T MATCH ITS QUERY").
   If a protocol's vocal policy is active, pass `--no-lyrics-check` for a faster
   timing-only iteration pass (the title heuristic still runs; network lyrics lookups are
   cached across runs). If the protocol has an `audio_policy`, the timeline also shows audio
   columns and advisory energy, transition and voice warnings; `--no-audio-check` skips them.

4. **Iterate.** If there are blocking issues (not-found, mismatch, duplicate, a protocol violation) or the timeline
   doesn't look right, revise the plan file and re-run step 3. Show the user the timeline before
   creating anything.

5. **Create.** Once the user approves, run the same command without `--dry-run`. This creates
   the playlist (privacy/title/description from the protocol, or generic defaults without one)
   and adds the resolved tracks in order. It then writes each verified track's `videoId` into
   the plan file, so later dry-runs and syncs use exactly these tracks. It prints the Data API
   quota it used (~800 of the 10,000 daily units for 15 tracks). One day's quota adds at most
   about 195 tracks; a longer playlist is built over multiple days (`references/ytmusicapi-guide.md`,
   "Quota"), or in one go with browser cookies from the user's own computer, so ask the user which
   before curating it. Report the playlist URL and
   final timeline back to the user.

6. **Review.** The user listens. If they want to inspect the live playlist's current contents
   with videoIds, run `scripts/build_playlist.py --show PLAYLIST_ID`.

7. **Sync edits.** If the user wants changes, edit the plan file and run
   `scripts/build_playlist.py [--protocol PATH] --sync PLAYLIST_ID --plan plan.json --dry-run`
   to preview, then without `--dry-run` to apply. This reconciles the live playlist to the plan
   with the fewest edits: the dry-run lists each remove, insert and move and its quota cost
   (50 units each). `--full-replace` adds every track again, then removes the old ones, at ~50 units per track
   removed and added. Pinned entries resolve to the same tracks, so only the entries you changed
   are re-searched. Repeat steps 6-7 as needed.

   To put tracks you already have videoIds for into a live playlist, add them to the plan
   (bare videoIds are fine) and `--sync` it, dry-run first. Don't edit the playlist with
   direct API calls: that skips the phase-timing, diversity, lyrics and boundary checks.

## Optional: avoid reusing tracks across playlists

By default this skill has no memory of past playlists — every run is independent, and nothing
above is added to any kind of exclude-list. Turn on no-reuse tracking only if the user asks not
to repeat tracks across playlists, or if a `--protocol` calls for it (e.g.
ketamine-infusion-playlist always uses this, so it never repeats a track from a prior session).

To opt in, pick (or have the consuming skill fix) a directory to hold this playlist's no-reuse
state — `exclude-playlists.json` (prior playlists whose tracks should never be reused) and
`exclude-tracks.json` (individually banned tracks). Either pass it as `--exclude-dir DIR` to
every command in the workflow above (steps 3, 5, 7), or — for a consuming skill that always
wants this on — bake it into that skill's `--protocol` config as `"exclude_dir"` so it never has
to pass `--exclude-dir` itself (see `references/exclude-lists.md`). A protocol's
`"data_subdir"` puts the lists in the private data repo instead, shared by every machine and
cloud session; it beats `exclude_dir` when the data repo is found. `--exclude-dir` on the command
line overrides both. Plan runs print which one is in use. With an exclude-dir in effect, from
any source:

- **Seed the playlist exclude-list (first run only).** If `exclude-playlists.json` doesn't
  exist yet in that dir, run `scripts/build_playlist.py --list-playlists`, show the user their
  library playlists, and ask which ones (if any) should be excluded from reuse. Add the chosen
  ones with `scripts/build_playlist.py --exclude-dir DIR --add-exclude ID [ID ...]`
  (`--remove-exclude ID [...]` undoes a mistaken add). Skip this on later runs — it persists.
- **Manage the permanent track exclude-list.** Individual tracks the user dislikes or that
  don't fit in practice can be permanently banned regardless of which playlist they'd come
  from: `scripts/build_playlist.py --exclude-dir DIR --list-exclude-tracks` /
  `--add-exclude-track "Artist - Title" [...]`.
- **Dry-run/create/sync** (steps 3/5/7) will then drop any track already used (by playlist or
  by the permanent track exclude-list) and flag it as an issue.
- **Finalize.** Once the user explicitly confirms a created playlist is done, run
  `scripts/build_playlist.py --exclude-dir DIR --finalize PLAYLIST_ID`. This is the only step
  that records the playlist in the exclude-list so its tracks aren't reused in a future
  playlist. Do not finalize on the user's behalf just because a create or sync succeeded.

Playlist id arguments (`--sync`, `--show`, `--finalize`, `--add-exclude`, ...) also accept a
YouTube or YouTube Music playlist URL, such as a phone's share link.

References (read only the one the task needs):
- `references/ytmusicapi-guide.md`: install, auth, API call shapes and gotchas, track
  resolution and pinning, unavailable tracks.
- `references/protocol-config.md`: the `--protocol` config schema.
- `references/exclude-lists.md`: no-reuse tracking with `--exclude-dir`.
- `references/data-repo.md`: the private data repo: layout, discovery, saving, setup.
- `references/cloud.md`: cloud sessions: preflight lines, environment setup, troubleshooting.
- `references/vocal-detection.md`: how the lyrics and title checks work, and their limits.
- `references/audio-analysis.md`: audio features, install, cost and the `audio_policy` keys.
