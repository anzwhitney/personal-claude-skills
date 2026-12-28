---
name: ketamine-infusion-playlist
description: Build a curated YouTube Music playlist timed to the phases of a ketamine infusion session (medically supervised, treatment-resistant depression). Use this whenever the user asks for a "ketamine playlist", "infusion playlist", to "build my ketamine music", or references their ketamine/infusion sessions and wants music. Uses the shared yt-music-playlist skill (ytmusicapi) to search real tracks and create an unlisted playlist on YouTube Music, following a fixed 50-minute, 3-phase protocol (Build / Peak / Wind-down) and never reusing tracks from prior session playlists.
---

Build a 50-minute YouTube Music playlist (40 min active infusion + 10 min comedown) for a
ketamine infusion session, following the fixed 3-phase protocol in
`references/phase-template.md` and encoded in `protocol.json`:
- **Build** (0:00-26:00): intensifying ambient/downtempo.
- **Peak** (26:00-39:00): immersive melodic electronic, anchored on Max Cooper.
- **Wind-down** (39:00-50:00+): gentle emergent closers. Read
`references/phase-template.md` and `references/curation-notes.md` before curating tracks — they
hold the full character description per phase and notes from prior sessions.

This skill is a thin layer of curation policy on top of the generic **`yt-music-playlist`**
skill, which does all the mechanical work (auth, track search/resolution, timeline validation,
playlist create/show/sync/finalize). This skill contributes no code of its own — only
`protocol.json` (the fixed phase/diversity/vocal-policy/exclude-dir config) and the curation
reference docs below. Every command in this workflow invokes the shared skill's
`build_playlist.py` with `--protocol protocol.json`; the exclude lists for no-reuse tracking
come from `protocol.json` too (its `data_subdir` in the user's private data repo, else the
legacy per-machine `exclude_dir`), so they never need to be passed separately. Every plan run
prints which exclude lists it used.

Personal data (exclude lists, session plans, voice verdicts, audio caches) lives in a private
data repo, never in the skills repo; see the shared skill's `references/data-repo.md`.

Define these once per session. When this skill loads, you're given its base directory (the
directory holding this `SKILL.md`); the shared skill is its sibling, wherever both are
installed (symlinked into the user skills dir locally, the clone's `.claude/skills/` in a cloud session):
```
KTM=<this skill's base directory>
YTM=$KTM/../yt-music-playlist
ENGINE=$YTM/scripts/build_playlist.py
PY=${YTM_PY:-~/.local/share/yt-music-playlist/venv/bin/python3}
DATAREPO=$YTM/scripts/datarepo.sh
PLANS=$(PYTHONPATH=$YTM/scripts $PY -c 'import ytm; print(ytm.plans_dir("ketamine-infusion-playlist"))')
```
Name the session's plan file `$PLANS/<YYYY-MM-DD>-<theme-slug>.json` (written `$PLAN` below;
`$PLANS` is `/tmp` when there's no data repo). When resuming a session, use its existing plan
file in `$PLANS`.
If the shared venv doesn't exist yet, create it and install the shared skill's
`requirements.txt` **and `requirements-audio.txt`** first (see `yt-music-playlist`'s
`references/ytmusicapi-guide.md` and `references/audio-analysis.md`). This protocol uses audio
analysis. Without the audio requirements, the dry-run still checks tracks already in the
feature cache, but can't analyze new ones.

## Hard rules

- **Instrumental only.** Every track must have no lyrics at all, except possibly a single
  final track that *starts* at/after 47:00 (a deliberate vocal closer). Enforced by
  `protocol.json`'s `vocal_policy` (mode `block`, exception after 47:00, last slot only) —
  don't rely on curation judgment alone.
- **No audible voice, not just no lyrics.** `protocol.json`'s `audio_policy` flags any track
  where a voice is heard in a meaningful share of the audio. That includes wordless vocals,
  chopped vocal samples and choirs, which the lyrics lookup can't see. Unobtrusive background
  voices are fine; a voice salient enough to draw attention is not.
  - The detector is often wrong (water and rain textures read as voice), so a "possible
    voice" flag means *ask the user to listen*. Give them the flag's link, which starts at the
    first detected voice.
  - Record their answer with `analyze_tracks.py --mark-voice salient|ok TRACK`. It then
    applies to every future session: `salient` tracks are always flagged, `ok` tracks never.
  - The same last-slot exception after 47:00 applies.
- **Timing.** The playlist may run well past 50:00 — the clinician fades the music out around
  then regardless of what's queued. The only hard rule is that no track may *start* at/after
  50:00; only the portion of Wind-down before 50:00 counts toward its length target.
  (`protocol.json`: `total_target_seconds` 3000, Wind-down's `count_to_boundary_only`.)

## Workflow

1. **Preflight.** Run `bash $YTM/scripts/cloud/preflight.sh` first. It builds the shared venv
   if needed (tell the user if it says this takes minutes), pulls the data repo, and prints a
   status line per item; see the shared skill's `references/cloud.md` for each. In a cloud
   session (`CLAUDE_CODE_REMOTE=true`), don't attempt interactive auth: on credentials MISSING
   or INVALID, or a host BLOCKED, stop before any write and point the user to
   `references/cloud.md`. With `data root MISSING-IN-CLOUD`, curate and dry-run but don't
   create, sync or finalize. Curation and dry-runs need no login. Before the first create, sync or prune of a session,
   run `$PY $YTM/scripts/setup_auth.py --verify-google`: playlist writes go through the
   YouTube Data API with the user's OAuth token. If it reports no credentials, the user runs
   the one-time setup in the shared skill's `references/ytmusicapi-guide.md`, "Google OAuth
   for playlist writes". (The credentials are account-level and shared with any other playlist
   skill built on `yt-music-playlist`.)

   **Save to the data repo** with `$DATAREPO save "<what changed>"` after each live create or
   sync, `--finalize`, `--add-exclude`/`--remove-exclude`, `--add-exclude-track`, `--mark-voice`,
   and analysis runs that grew the caches; save dry-run pins once at the end of the turn. It
   commits and pushes straight to the data repo's main branch, and is a no-op without a data
   repo. If it exits 3 (a conflicting change elsewhere), tell the user; don't force anything.

1b. **Check for unavailable tracks.** Run
   `$PY $ENGINE --protocol $KTM/protocol.json --check-availability`.
   - For the candidate pools (`--list-pools`), remove unavailable
     tracks right away with `--prune-unavailable`. The user has asked for this standing
     cleanup, so it needs no confirmation.
   - For any finished session playlist it reports, tell the user which tracks need replacing
     and offer replacements, to be applied via `--sync` only with their approval.

1c. **Add a candidate pool** (only when the user has a new playlist to draw tracks from). Run
   `$PY $ENGINE --protocol $KTM/protocol.json --add-pool ID --note "<what's in it, how to use it>"`,
   then queue its tracks for full analysis at home with
   `$PY $YTM/scripts/analyze_tracks.py --queue --pools --protocol $KTM/protocol.json`, and
   `$DATAREPO save "Add pool <name>"`. Every session sees it from then on, with no change to this
   repo. Adding it again updates its name and note; `--remove-pool ID` forgets it.

2. **Seed the playlist exclude-list (first run only).** If
   `--list-exclude-tracks` shows the exclude lists' directory has no `exclude-playlists.json` yet, run
   `$PY $ENGINE --list-playlists`, show the user their library playlists, and ask which ones (if
   any) are prior ketamine-session playlists whose tracks should never be reused. Never add the
   candidate pools (`--list-pools`): they're collections of tracks
   to use, not sessions. Add the chosen
   ones with `$PY $ENGINE --protocol $KTM/protocol.json --add-exclude ID [ID ...]`. Skip this
   step on later runs — the exclude-list persists. (`--remove-exclude ID [...]` undoes a
   mistaken add.)

3. **Manage the permanent track exclude-list.** Separately from playlists, individual tracks
   the user dislikes or that don't fit in practice can be permanently banned regardless of
   which playlist they'd come from. `$PY $ENGINE --protocol $KTM/protocol.json
   --list-exclude-tracks` shows the current list; `--add-exclude-track "Artist - Title" [...]`
   adds to it. If the user mentions a track they don't want to hear again, add it here rather
   than noting it in prose.

4. **Curate.** Propose candidate tracks for each phase (as "Artist - Title" strings), honoring
   the phase-template's character descriptions, `curation-notes.md`, the diversity rule (prefer
   non-consecutive artists; cap ~2-3 tracks per artist per playlist, except the
   Max-Cooper-heavy Peak), and the instrumental-only hard rule above. Write queries as the exact
   artist and title ("Artist - Title"; "Artist Title Album" also works when the dashed form
   resolves wrongly): every resolution is checked against them. To pick
   between versions (album vs compilation, edit, live), or to sanity-check a track's vocal
   status before committing it, audition candidates with
   `$PY $YTM/scripts/search_tracks.py -n 5 "Artist - Title"` (add `--deep` to list every
   release carrying the title). Pin the one you want as
   `{"query": "Artist - Title", "videoId": "..."}` in the plan.

   **Use the audio analysis while curating**, since the protocol cares how tracks *feel*:
   - `$PY $YTM/scripts/analyze_tracks.py --library --protocol $KTM/protocol.json` lists the
     tracks that are already fully analysed and unused. **In a cloud session, pick from these
     first**: new tracks there usually get only a 30-second preview analysis, which can't check
     how a track opens and can miss a voice. New tracks are still allowed; when you show the
     timeline, name the ones marked `(preview)`.
   - `$PY $YTM/scripts/analyze_tracks.py "Artist - Title" ...` shows voice%, arousal
     (energy, 1-9), relaxed, loudness, start>end level, bpm, key and styles for candidates.
   - **Build** should climb in arousal across its ~26 minutes, gradually and without big steps.
     **Peak** holds the highest arousal. **Wind-down** steps back down.
   - `--similar-to "<a track that worked>" CANDIDATES...` finds candidates that sound like
     known-good tracks from `references/curation-notes.md`. Use it when the user asks for a
     mood ("like the Beach session", "darker", "more water-like").
   - Once a draft plan exists, `analyze_tracks.py --plan $PLAN --transitions`
     shows each join's loudness, energy, tempo and key change, so tracks can be reordered or
     swapped before the dry-run.
   - Uncached tracks take ~15-30s each to analyze. Batch candidates into one call. Don't worry about resolving exact runtimes by hand — the next step checks
   that mechanically. Write the plan to `$PLAN`:

   Pick `<theme>` from the playlist's dominant texture or mood (e.g. "Water", "Thunderstorm",
   matching the style of past sessions in `curation-notes.md`), not a date — the user doesn't
   make one-off playlists per session, so a date or "Session" in the title is misleading.

   ```json
   {
     "title": "Ketamine — <theme>",
     "phases": [
       {"name": "Build", "tracks": ["Artist - Title", {"query": "Artist - Title", "videoId": "..."}]},
       {"name": "Peak", "tracks": ["Max Cooper - ...", "..."]},
       {"name": "Wind-down", "tracks": ["Artist - Title", "..."]}
     ],
     "vocal_ok": ["Artist - Title"]
   }
   ```

   A track entry is a string, a bare videoId (e.g. from `analyze_tracks.py`; looked up, not
   searched), or an object pinning a `videoId` (or giving `album`/`duration` hints); see the
   shared skill's `references/ytmusicapi-guide.md`, "Track resolution".
   `vocal_ok` is optional — a list of queries (or videoIds) to manually clear if the automated
   vocal check flags a verified false positive.

5. **Dry-run.** Run `$PY $ENGINE --protocol $KTM/protocol.json --plan $PLAN
   --dry-run`. It resolves every track and checks it against its query: a **MISMATCH** (wrong
   artist or title, e.g. another track by the same artist) is blocking, and the issue lists
   better candidates to pin. It drops any track not
   found or already used (by playlist or by the permanent track exclude-list); flags diversity,
   timing, and instrumental-rule issues (all per `protocol.json`); and prints a full timeline
   with cumulative start times. Nothing is created yet. The instrumental check makes real
   lyrics-lookup network calls (cached across runs) — pass `--no-lyrics-check` for a faster
   timing-only iteration pass (the title heuristic still runs). With the protocol's
   `audio_policy`, the timeline also shows each track's audio summary. It adds advisory
   warnings for audible voice, abrupt loudness/energy/tempo jumps, and Build/Wind-down steps
   against their rising/falling arc. `--no-audio-check` skips this for timing-only passes.
   Treat the audio warnings as prompts to listen and weigh up, not hard rules. The mood models
   are coarse, and a deliberate contrast can be right.
   The dry-run also rewrites the plan file, pinning each verified track's `videoId`, so the
   live create uses exactly the tracks it checked (`--no-pin` to skip). Approximate matches
   aren't pinned: check them, then pin the right `videoId`. When changing a pinned entry's
   `query`, delete its `videoId` too.

6. **Iterate.** If there are blocking issues (not-found, mismatch, duplicate, already-used, a track starting at/after
   50:00, confirmed vocals, or total under 50:00) or the timeline doesn't look right, revise the
   plan file and re-run step 5. Resolve or consciously accept each audio advisory, and mention
   any accepted ones to the user when showing the timeline. Show the user the timeline before creating anything.

7. **Create.** Once the user approves, run the same command without `--dry-run`. This creates
   an **unlisted** playlist titled per the plan's `title` (`protocol.json`'s `privacy_status`
   controls visibility) and adds the resolved tracks in phase order: the ones the dry-run pinned,
   so what was checked is what's created. It also pins any remaining (approximate) matches, so
   later syncs keep exactly these tracks. **It is deliberately NOT added
   to the exclude-list yet** — a successful create doesn't mean the user is done, since they
   need to listen to it first. Report the playlist URL and final timeline back to the user, and
   tell them the next three steps. Then `$DATAREPO save "Create <title>"`.

8. **Review.** The user listens. If they want to inspect the live playlist's current contents
   with videoIds, run `$PY $ENGINE --show PLAYLIST_ID`.

9. **Sync edits.** If the user wants changes, edit the plan file and run
   `$PY $ENGINE --protocol $KTM/protocol.json --sync PLAYLIST_ID --plan $PLAN --dry-run` to
   preview, then without `--dry-run` to apply. This reconciles the live playlist to the plan
   with the fewest edits (the dry-run lists them, at 50 Data API units each), without treating
   the playlist's own current tracks as already-used. Repeat steps 8-9 as needed. To add tracks
   you already have videoIds for, put them in the plan (bare videoIds are fine) and sync; never
   edit the playlist with direct API calls, which skips the phase, diversity, lyrics and 50:00
   checks.

10. **Finalize.** Once the user explicitly confirms the playlist is done, run
    `$PY $ENGINE --protocol $KTM/protocol.json --finalize PLAYLIST_ID`. This is the only step
    that records the playlist in the exclude-list so its tracks aren't reused in a future
    session. Do not finalize on the user's behalf just because a create or sync succeeded.
    A playlist id argument may also be the playlist's share URL.

    Then stock up for next time, without asking (the user has approved this standing step):
    pick about 30 tracks that would suit future sessions (spread over the three phases, in the
    vein of this session and `curation-notes.md`, not already in `--library`), and queue them for
    full analysis at home with `$PY $YTM/scripts/analyze_tracks.py --queue "Artist - Title" ...`.
    It skips any it reports as a MISMATCH or NOT FOUND.
    Finish with `$DATAREPO save "Finalize <title>"`.

11. **Optional follow-up.** If the user mentions standout tracks or things that didn't work
    after a session, append a short note to `references/curation-notes.md` for next time (and
    consider whether a disliked track belongs in the permanent track exclude-list, step 3).

For ytmusicapi call details (auth setup, API shapes, gotchas), see the shared
`yt-music-playlist` skill's `references/ytmusicapi-guide.md`; for the `protocol.json` schema,
its `references/protocol-config.md`.
