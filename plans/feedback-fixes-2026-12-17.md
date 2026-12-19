# Plan: address yt-music-playlist / ketamine-infusion-playlist usage feedback

Inputs: `usage-feedback/yt-music-playlist.md`, `usage-feedback/ketamine-infusion-playlist.md` (main @ baeba25),
branch `verify-track-resolution` (6 commits, unpushed, merge-base c2c1034, 20 behind main; worktree
`/Users/anz/personal-claude-skills-resolve`).

Run tests with `~/.local/share/yt-music-playlist/venv/bin/python -m unittest discover -s scripts`
from `yt-music-playlist/` (main: 18 tests OK; branch `tests/`: 22 tests OK).

---

## 1. Audit of `verify-track-resolution`

### What it does
- `scripts/match.py` (new, pure): folds/normalizes artist+title, strips descriptive suffixes, keeps
  version tags (live/remix/edit...), scores candidates → `ok` / `close` (fuzzy ≥0.9, advisory) /
  `mismatch` (blocking). `rank_candidates`, `ambiguity_note` (equal matches of different length).
- `ytm.py`: `resolve_candidates` searches songs (full page ~20), escalates to the artist's whole
  catalog (`get_artist`/`get_artist_albums`/`get_album`, cached in `catalog-cache.json`, 7-day TTL)
  then videos, until a candidate verifies. Plan entries may be objects
  `{"query","videoId","album","duration","note"}` (`normalize_entry`); a `videoId` pins the track,
  looked up via `get_watch_playlist` (`lookup_video`), query then only checked (status `pinned`,
  disagreements become notes).
- `build_playlist.py`: MISMATCH / INVALID ENTRY / DUPLICATE are blocking; timeline shows videoId and
  match marks; `pin_plan` writes verified (ok/close) videoIds into the plan after a live create/sync,
  and on dry-run only with `--pin`; `vocal_ok` accepts videoIds; `--add-exclude-track` accepts
  videoIds and refuses mismatches.
- `search_tracks.py` / `analyze_tracks.py` use the same verified resolution; `--deep`, `--album`,
  `--duration` hints; exit 2 on mismatches.
- Docs: SKILL.md (both skills), ytmusicapi-guide "Track resolution", protocol-config, README.

### Feedback coverage (offline probe of `match.match_track` on the feedback's cases)

| Feedback item | Status on branch |
|---|---|
| Top hit wrong for exact "Artist - Title" (Max Cooper Pulse→Repetition, Fireplace, Angèle Dubeau, Tibetan Eclipse swap, Toto/Cardi B/Cranberries hits, Gas→Lady Gaga) | **Fixed**: wrong hits are `mismatch`; catalog escalation should find the real track (needs live check). |
| Dry-run warning when resolved title differs from query | **Fixed** (blocking MISMATCH with better candidates listed). |
| Same query resolves differently between runs | **Partly**: verification + ranking makes it far more stable; pinning makes it deterministic, but dry-run pins only with opt-in `--pin`, so the dry-run → live sequence can still differ for equally-ranked `ok` candidates. |
| Bare videoId in a `build_playlist.py` plan treated as a search query | **Not fixed**: `normalize_entry` treats any string as a query. Only `{"videoId": ...}` objects work. (`analyze_tracks` and `--add-exclude-track` do accept bare ids.) |
| Near-identical artists (Algal Bloom vs Algae Bloom) | **Fixed for dashed queries** (artist check). |
| **Dash-less queries** — the workaround sessions actually used (`Max Cooper The Missing Piece`, `Algal Bloom Break Interval Music`, `Max Cooper Penrose Tiling Unspoken Words`, `Wolfgang Voigt Gas Pop 1`) | **Regression**: with no " - " the whole query is compared as the title, so the *correct* track is always `mismatch` → blocking. Must fix. |
| Numbered titles (`Thunderstorm Piano IV` vs `II`, `Autumn Music 2`, `Pop 1`) | **Gap**: `IV` vs `II` scores 95% → `close` (advisory only); if the right one is missing, the wrong number is picked silently-ish. Must fix. |
| Hour-long variant (`Crackling Flame Sound` → 1-hour track) | **Gap**: "(1 Hour)" not a version tag → `ok`. Phase timing catches it, but should be a mismatch. |
| `Max Richter - Autumn 1` vs title `Richter: Autumn 1 (2022)` | `mismatch` (false negative, fails loud). Nice-to-have: strip a leading "<artist-name-token>:" composer prefix. |
| `-`-leading videoIds in analyze_tracks | Not touched (and see §2: main already documents `--`). |
| certifi / Python 3.13 / curation-notes cache / Field Recording arc | Not touched (not resolution items). |
| videoId-based playlist edit path | Indirectly: pinned objects + `--sync` give a checked edit path. |

### Quality
Solid design and code; well-documented; tests use real observed fixtures. Problems:
1. Dash-less regression and numeral/hour gaps above.
2. Overlap with main's newer track-identity work (`ytm.track_key`/`label_key`/`UsedTracks`, commit
   964fc2f…a11bf7a): two normalizers with separate version-tag lists. Acceptable for now (different
   jobs: identity vs query verification); don't unify in this stack, add a comment cross-referencing.
3. Branch's own `seen_ids` DUPLICATE check is superseded by main's `in_plan` recording-level
   duplicate check → drop the branch's.
4. Tests live in `yt-music-playlist/tests/`; main's convention is `scripts/test_*.py`
   (`unittest discover scripts`). Move them.
5. `pin_plan` pins `close` matches too; with dry-run pinning by default (see B5) pin only `ok` on
   dry-run (keep ok+close on approved live create/sync).
6. A pinned entry whose query no longer matches only yields a "resolution note". With auto-pinning,
   editing a query but leaving the stale videoId is a real hazard → make it a loud, explicitly
   labelled advisory (still non-blocking, since pinning is the documented way to accept a mismatch).
7. Catalog escalation can be slow on first use for huge "sleep music" catalogs (cached afterwards).
   Acceptable; mention in docs.

**Verdict: keep, rebase, then revise in follow-up branches** (not redo).

### Rebase onto main (tried in a throwaway worktree)
- `de40e18` match.py: clean.
- `7c9ab7a` ytm.py: trivial import conflict (`import time` vs `import unicodedata` → keep both).
- `8ffa816` build_playlist.py: 4 real conflicts with main's track-identity/voice-verdict work:
  - `BLOCKING_MARKERS`: union → `("NOT FOUND","ALREADY USED","DUPLICATE","TOTAL","STARTS AT/AFTER BOUNDARY","HAS VOCALS","MISMATCH","INVALID ENTRY")`.
  - `_apply_audio_checks`: keep main's `voice_verdict(...)` call, add `or track["videoId"] in vocal_ok_queries`.
  - helpers: keep both main's `_where_used` and branch's `_resolved_name`/`_add_match_issues`/`pin_plan`/`dump_plan`.
  - `build_timeline` loop: branch's normalize/resolve/`plan_ref`/`_add_match_issues` front half, then
    main's `used.match` / other-version advisories / `in_plan` DUPLICATE (drop branch `seen_ids`
    and its excluded_ids check; main's signature uses `used: UsedTracks`, not `excluded_ids`).
    `cmd_sync` likewise keeps main's `used` handling plus branch's `pin` param.
- `86d9857` analyze/search_tracks: clean.
- `2f60f50` docs: clean.
- `967a128` ketamine docs: modify/delete conflict on `ketamine-infusion-playlist/references/ytmusicapi-guide.md`
  (main deleted the stale copy in 74ad88c) → drop that hunk (`git rm`).

Overall: moderate, ~30 min of careful merging in one file.

---

## 2. Remaining items — decisions

| Item | Decision |
|---|---|
| Bare videoIds in `build_playlist.py` plans | Do (B5). In `normalize_entry`, a string matching `VIDEO_ID_RE` (11 chars `[A-Za-z0-9_-]`, so no spaces) → `{"videoId": s}`. Risk: an 11-char single-word query ("Thunderbird") is misread; acceptable, since lookup then fails loudly (`NOT FOUND (pinned videoId …)`) with a hint to write `{"query": ...}`. Same rule `analyze_tracks` already uses. Lookup via the branch's `lookup_video` (`get_watch_playlist`) — feedback said `get_song`, but `get_watch_playlist` gives artists/album/length; fall back to `get_song` only if it returns nothing. |
| Dry-run pin reuse on live runs | Do (B5): make dry-run pin by default (`--no-pin` to suppress); drop `--pin` or keep it as a no-op alias. Plans are scratch files (`/tmp/plan.json`) the agent owns, and the workflow is always dry-run → approve → live; the feedback's whole complaint is that this sequence isn't deterministic. Pin only `ok` on dry-run. |
| `-`-leading videoIds in analyze_tracks | Main already documents `--` in the module docstring (40f9b7b, before the feedback) but the session still hit argparse's bare error. Fix the behaviour (B1): `parse_known_args`, then treat unknown args matching `^-[A-Za-z0-9_-]{10}$` as tracks; still error on other unknowns. Apply the same to `build_playlist.py --add-exclude-track` and `search_tracks.py` if they take positional/ nargs ids. |
| certifi SSL context for model downloads | Do (B1). |
| Python 3.13 / `uv venv --python 3.13` in install docs | Do (B1). Note: `uv venv` creates a venv **without pip**, so `venv/bin/pip install` breaks — docs must use `uv pip install --python <venv>/bin/python -r …` (or `uv venv --seed`). |
| curation-notes "already in the audio cache" | Do (B2): reword as machine-local. The cloud plan (Part 4 "commit the feature caches") may make it true again; it should update the wording then. |
| Exclude Field Recording-styled tracks from Build arc check | Do (B2), generically: `audio_policy.arc_exclude_styles` in the engine; ketamine's protocol sets `["Field Recording"]`. |
| Direct videoId-based playlist edit path (setVideoId moves) | **Don't build.** Once bare videoIds work in plans, `--sync` (dry-run, then live) is the checked edit path — the feedback's own conclusion. Document in both SKILL.md files that ad-hoc ytmusicapi edits bypass phase/diversity/lyrics/50:00 checks and should not be used. (`--sync` is a full replace and only for not-yet-finalized playlists; that's fine.) |

---

## 3. Stack (bottom on main; cloud-sessions branches go on top of B5)

Keep the current top-level skill layout throughout. Small independent fixes go at the bottom so
they can merge first.

```
main
 └─ B1 ytm-setup-and-cli-fixes
     └─ B2 ytm-arc-exclude-field-recordings
         └─ B3 ytm-verified-resolution          (rebased verify-track-resolution)
             └─ B4 ytm-resolution-matcher-fixes
                 └─ B5 ytm-plan-videoids-and-dryrun-pins
                     └─ (cloud-sessions plan branches)
```

Leave the original `verify-track-resolution` branch untouched as a backup; B3 is a new branch.

### B1 `ytm-setup-and-cli-fixes`
Goal: fresh-machine setup works; dash-led videoIds just work.
Files: `yt-music-playlist/scripts/audio.py`, `requirements-audio.txt`, `scripts/analyze_tracks.py`,
`references/ytmusicapi-guide.md`, `references/audio-analysis.md`, `SKILL.md` (preflight wording),
new `scripts/test_analyze_args.py`, `scripts/test_audio.py`.
Changes:
1. `audio.py`: `_download_context()` → `None` if `SSL_CERT_FILE` or `SSL_CERT_DIR` is set (respect
   user/corporate CAs), else `ssl.create_default_context(cafile=certifi.where())`; if certifi isn't
   importable, `None`. `ensure_models` passes `context=` to `urlopen`. Add `certifi` to
   `requirements-audio.txt`.
2. `analyze_tracks.py`: factor arg parsing into `parse_args(argv)`; `parse_known_args`; unknowns that
   match `^-[A-Za-z0-9_-]{10}$` are appended to `tracks`; any other unknown → `parser.error`. Keep the
   docstring note on `--` / `=` (still needed for `--similar-to -X…`). Same treatment in
   `build_playlist.py --add-exclude-track` if it uses `nargs`.
3. Install docs (`ytmusicapi-guide.md` install step, `audio-analysis.md` line ~17, SKILL.md preflight):
   require Python ≤3.13 (essentia-tensorflow pin has no cp314 wheel); recommended
   `uv venv --python 3.13 ~/.local/share/yt-music-playlist/venv` +
   `uv pip install --python ~/.local/share/yt-music-playlist/venv/bin/python -r requirements.txt`;
   fallback `python3.13 -m venv …` + `venv/bin/pip install …`. Drop the "Homebrew Python 3.11 on
   this machine" line. Mention python.org builds lack a CA bundle and that downloads now use certifi.
Tests: `_download_context` with/without `SSL_CERT_FILE` (monkeypatched env); `ensure_models` passes a
context (mock `urllib.request.urlopen`, fake MODELS dict / tmp dir); `parse_args(["-X4JPBx0Ez0", "Artist - T"])`
yields both tracks; `parse_args(["--bogus"])` exits 2.
Acceptance (offline): all tests pass; `analyze_tracks.py --help` still renders.
Deferred to user: a real model download on a python.org 3.13 build without `SSL_CERT_FILE`.

### B2 `ytm-arc-exclude-field-recordings`
Goal: field recordings' noisy arousal no longer trips the arc check; accurate cache claim.
Files: `yt-music-playlist/scripts/build_playlist.py`, `references/protocol-config.md`,
`references/audio-analysis.md` (short note), `ketamine-infusion-playlist/protocol.json`,
`ketamine-infusion-playlist/references/curation-notes.md`, new `scripts/test_arc.py`.
Changes:
1. Extract the arc block of `_apply_audio_checks` into pure `_arc_issues(resolved_phases, segment_configs, audio_policy) -> list[str]`.
2. New `audio_policy.arc_exclude_styles` (default `[]`): a track is excluded from both the pairwise
   step check and the rank-trend check if any of its top-2 `styles` names (the ones the timeline
   shows) contains one of the strings, case-insensitive (e.g. Discogs `Non-Music/Field Recording`).
   Emit one advisory per phase listing skipped tracks ("arc check skips field recordings: …").
   Skip the phase if <2 remain (existing rule).
3. `ketamine-infusion-playlist/protocol.json`: `"arc_exclude_styles": ["Field Recording"]`.
4. Document the key in protocol-config.md.
5. curation-notes.md line 16: "Their tracks are in the audio cache of the machine that analyzed
   them; on a new machine each first lookup analyzes the track (~15-30 s each)." Also note the
   reference arousal figures there include field-recording openers.
Tests: `_arc_issues` with synthetic tracks: the feedback's Build (field recording 4.6 then 3.7→4.6
climb) produces no trend warning with the exclusion and does without; exclusion matches on 2nd style;
empty config = old behaviour.
Acceptance (offline): tests pass; protocol JSON parses (`python -m json.tool`).
Deferred: none needed (optionally re-dry-run "Autumn Forest").

### B3 `ytm-verified-resolution`
Goal: land the existing branch on current main.
How: new branch from B2; `git cherry-pick` the 6 commits of `verify-track-resolution` in order
(preserve messages/authorship), resolving conflicts as in §1 "Rebase". Then one extra commit
"Move resolution tests into scripts/" (`git mv tests/test_match.py scripts/`, `tests/test_resolve.py
scripts/`, drop their `sys.path.insert`, fix docstring run commands) — or fold the move into the
commits that add them (preferred, per the user's history rules).
Also: drop the branch's `seen_ids` DUPLICATE (main's `in_plan` covers it); add a one-line comment in
`match.py` pointing at `ytm.track_key` (identity) vs this module (query verification).
Acceptance (offline): `unittest discover -s scripts` passes (18 + 22 tests); `git grep -n '<<<<<<<\|>>>>>>>'`
empty; `python -c 'import build_playlist, search_tracks, analyze_tracks'` from scripts/ succeeds;
a fake-client test exercising `build_timeline` with a mismatch → issue contains "MISMATCH" and
`blocking_issues` returns it; a used-track case still gives "ALREADY USED" (add if not present).
Deferred: live dry-run of a known plan.

### B4 `ytm-resolution-matcher-fixes`
Goal: the matcher accepts the query forms sessions actually use and rejects near-miss numbers.
Files: `scripts/match.py`, `scripts/test_match.py`, `references/ytmusicapi-guide.md` (Track
resolution), both SKILL.md curate steps (remove "without album words" advice — both forms now work).
Changes:
1. Separator-less queries: if the candidate's core title tokens occur contiguously in the folded
   query **and** at least one candidate artist's tokens also occur in it → `ok`; leftover tokens must
   be covered by artist/album tokens for `ok`, else `close` (e.g. `Wolfgang Voigt Gas Pop 1` →
   "wolfgang voigt" uncovered → `close`). Title-only queries keep today's behaviour (exact core).
   Require the title-token match to be ≥2 tokens or the full query when no artist is present, to avoid
   1-word titles matching everything.
2. Numerals: if query and candidate core titles differ in any number token (arabic or roman
   i–xx, compared as values) → `mismatch` ("number differs"), regardless of fuzzy ratio.
3. Duration-variant tags: treat `\d+\s*(hour|hours|hr|hrs)`, `loop`, `looped` in brackets/suffix as
   version tags (so "(1 Hour)" mismatches unless asked for).
4. Composer prefix: if candidate title is "X: rest" and X folds to a token of a candidate artist,
   also offer "rest" as a core (`Max Richter - Autumn 1` → ok).
Tests: add every feedback pair as a fixture (the table in §1; expected statuses:
`Max Cooper The Missing Piece`→The Missing Piece ok, →Perpetual Motion (Edit) mismatch;
`Algal Bloom Break Interval Music`→III. Break (album Break Interval Music) ok;
`Algal Bloom III. Break`→Algae Bloom Red Tide mismatch; `Max Cooper Penrose Tiling Unspoken Words` ok;
`Wolfgang Voigt Gas Pop 1`→Gas Pop 1 close; `Rainfall Keys - Thunderstorm Piano IV`→II mismatch;
`Crackling Flame Sound`→"Crackling Flame Sound (1 Hour)" mismatch; `Max Richter - Autumn 1`→
"Richter: Autumn 1 (2022)" ok). All existing match tests still pass.
Acceptance (offline): tests pass.
Deferred: live `search_tracks.py` on the feedback queries (list them in the PR body for the user).

### B5 `ytm-plan-videoids-and-dryrun-pins`
Goal: dry-run results are what the live run uses; plans may hold bare videoIds.
Files: `scripts/ytm.py` (`normalize_entry`, `lookup_video`), `scripts/build_playlist.py`
(`pin_plan`, flags, pinned-mismatch advisory, docstring), `scripts/test_resolve.py`, both SKILL.md,
`references/ytmusicapi-guide.md`.
Changes:
1. `normalize_entry`: string matching `VIDEO_ID_RE` → `{"query": None, "videoId": s, ...}`.
   NOT FOUND message for such entries adds: "if this is a query, write it as {\"query\": …}".
   `lookup_video`: fall back to `client.get_song(videoId)["videoDetails"]` (title, author,
   lengthSeconds) when the watch playlist lacks the id.
2. Dry-run pins by default: add `--no-pin`; `--pin` kept as a hidden no-op for compatibility (or
   removed — implementer's choice, document it). Dry-run pins only `ok`; create/sync pin `ok`+`close`.
   Print the pinned count. Bare-videoId entries are already pinned; leave them as strings.
3. Pinned entry whose query check is `mismatch` → issue `[phase] PINNED TRACK DOESN'T MATCH ITS QUERY
   (did you change the query and keep the old videoId?)` — advisory, not in BLOCKING_MARKERS.
4. Docs: plan entries may be bare videoIds; dry-run rewrites the plan with pins (delete a `videoId`
   when changing its `query`); "To edit a live playlist with known videoIds, put them in the plan and
   use `--sync` (dry-run first). Don't edit via ytmusicapi directly — that skips phase, diversity,
   lyrics and 50:00 checks." Update ketamine SKILL steps 5/7/9 accordingly.
Tests (fake client, as in test_resolve): bare videoId plan entry → `get_watch_playlist` called,
no `search` call; dry-run `cmd_plan` on a tmp plan writes `{"query","videoId"}` for an ok entry and
leaves a mismatch and a close entry untouched; `--no-pin` leaves the file byte-identical; a second
run on the pinned plan makes no `search` calls; pinned-mismatch advisory present and non-blocking;
`dump_plan` keeps one entry per line.
Acceptance (offline): tests pass; `build_playlist.py --help` lists `--no-pin`.
Deferred: live dry-run → create on a real plan with a bare videoId (e.g. `ZGnWdL09Buk`), then
`--show` matches the dry-run timeline exactly.

### Notes for implementers
- Commit in small logical units; keep conflict-resolution changes inside the commit they belong to.
- No live YouTube access needed for any acceptance check; never run a non-dry-run create/sync.
- Branch from the previous stack branch; use `gh stack` for the PRs if installed.

---

## 4. Open questions (with recommendations)

1. **Dry-run rewrites the plan file by default** (pins `ok` tracks)? — Recommend **yes**, with
   `--no-pin`; it's the only way the dry-run guarantees the live run. Alternative: keep opt-in
   `--pin` and have SKILL.md always pass it.
2. **Bare 11-char strings in plans always treated as videoIds** (an 11-letter one-word query would be
   misread and fail loudly)? — Recommend **yes**, matching analyze_tracks.
3. **Build the direct setVideoId edit tool?** — Recommend **no**; videoIds in plans + `--sync` covers
   it with all checks.
4. **B3 as a new branch, leaving `verify-track-resolution` (and its worktree) untouched?** —
   Recommend **yes**; delete the old branch after B3 merges.
5. **Matcher false-negative policy for dash-less queries with unexplained words**
   (`Wolfgang Voigt Gas Pop 1`): `close` (advisory, not auto-pinned on dry-run) vs `ok`? — Recommend
   **close**.
6. **Arc exclusion scope**: top-2 styles, both pairwise and trend checks, any phase? — Recommend
   **yes to all**, configured per protocol (ketamine opts in).
7. **Stack order: small fixes (B1, B2) below the resolution work** so they can merge first? —
   Recommend **yes**.
