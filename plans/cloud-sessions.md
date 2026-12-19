# Make the playlist skills runnable in cloud Claude Code sessions

Status: **decided, ready to implement**. Drafted 2026-08, rewritten 2026-12-17 against the
top of the feedback stack (`ytm-plan-videoids-and-dryrun-pins`, worktree
`/Users/anz/personal-claude-skills-feedback`). It folds in `data-api-scoping.md` (Branches
C2–C4 below come from its 2a/2b/2c; that file stays as the background research for quota and
gap numbers) and the user's decisions of 2026-12-17.

Goal: a cloud session (claude.ai/code, Anthropic-hosted) can run `yt-music-playlist` end to
end (dry-run, create, sync, finalize, audio checks) and `ketamine-infusion-playlist`, which
drives it. The playlists land in the user's **real** Google account (YTM Premium).

## Decisions (settled; don't reopen)

1. **Auth is hybrid.** ytmusicapi **unauthenticated** for every read and search. The
   **YouTube Data API v3** with an OAuth refresh token for every playlist write, **locally
   too** (one write path, exercised every session). Sync becomes diff-based to fit quota.
   - The OAuth consent screen is **published "In production"** (unverified; one warning at
     consent, then tokens last until revoked or 6 months unused).
   - The browser-cookie write path stays **temporarily** as a local fallback,
     `YTM_WRITER=browser`. **Follow-up, not in this stack:** after the user's live checks
     pass, delete it together with `browser.json` handling, `setup_auth.py`'s header-paste
     flow, and the `YTM_READ_AUTH=browser` escape hatch.
   - No dedicated Google account: the credential is for the user's real account.
2. **User data lives in a separate PRIVATE data repo.** The skills repo stays public and
   holds no personal data. Exclude lists, plan files (with pins), voice verdicts, audio
   feature/embedding caches and the lyrics cache go to the data repo. Creating that repo and
   importing existing data are **[USER] steps** (outward-facing), not implementer work.
3. **Dry-run pins by default** (`--no-pin` to suppress). Already implemented in the feedback
   stack.

## Baseline: the top of the feedback stack (verified 2026-12-17)

Base every reference on branch `ytm-plan-videoids-and-dryrun-pins`, not `main`. If any of this
is untrue when you start, stop and ask.

- **Layout.** Skills are top-level dirs, `yt-music-playlist/` and
  `ketamine-infusion-playlist/`. No `.claude/skills/`, no repo `.claude/settings.json`.
  `install.sh` symlinks every top-level dir with a `SKILL.md` into `~/.claude/skills/`,
  skipping `claude-config`.
- **Tests** are `yt-music-playlist/scripts/test_*.py` (`test_match`, `test_resolve`,
  `test_build_timeline`, `test_arc`, `test_audio`, `test_analyze_args`, `test_setup_auth`,
  `test_ytm`). Run from the skill dir:
  `~/.local/share/yt-music-playlist/venv/bin/python3 -m unittest discover -s scripts`. No
  network. Tests that touch state patch `ytm.STATE_DIR` / `ytm.CATALOG_CACHE_FILE` directly
  (see `test_resolve.py`, `test_build_timeline.py`).
- **`scripts/ytm.py`.**
  - `STATE_DIR = ~/.local/share/yt-music-playlist`, `AUTH_FILE = STATE_DIR/browser.json`,
    `LYRICS_CACHE_FILE = STATE_DIR/lyrics-cache.json`,
    `CATALOG_CACHE_FILE = STATE_DIR/catalog-cache.json` (line ~362, 7-day TTL, 2.6 MB).
  - `get_client()` returns `YTMusic(str(AUTH_FILE))` or raises. Used by
    `build_playlist.main()`, `search_tracks.py`, `analyze_tracks.py`.
  - `parse_args_with_video_ids(parser, argv)` shields dash-led videoIds; all three CLIs use it.
  - Resolution: `normalize_entry` (bare 11-char strings become `{"videoId": s}`),
    `resolve_candidates`, `resolve_entry`, `catalog_candidates`, `lookup_video` /
    `_lookup_song`. Matching is in `scripts/match.py`.
  - Exclude lists: `load/save/add_to/remove_from_exclude_list`, `load/save/add_to_exclude_tracks`,
    `get_excluded_playlist_tracks`, `get_used_tracks(client, exclude_dir)` (reads every
    finalized playlist **live** via `get_playlist`).
- **`scripts/audio.py`** imports `STATE_DIR`. `MODELS_DIR`, `AUDIO_TMP_DIR`,
  `FEATURES_CACHE_FILE` (240 KB), `EMBEDDINGS_CACHE_FILE` (1.4 MB), `VOICE_VERDICTS_FILE`, all
  under `STATE_DIR`. `_download_context()` uses certifi. `fetch_audio(video_id, dest_dir,
  attempts=3)` runs yt-dlp.
- **`scripts/build_playlist.py`.**
  - `resolve_exclude_dir(cli, protocol, protocol_path)`: CLI wins, else protocol
    `exclude_dir` with `~`/env expansion, relative paths resolved against the protocol file.
  - `cmd_plan`, `cmd_sync` (full replace: `remove_playlist_items` with `setVideoId`, then
    `_add_items_with_retry`), `cmd_show` (prints `setVideoId`), `cmd_list_playlists`,
    `cmd_add_exclude`, `cmd_finalize`, `cmd_check_availability`, `cmd_prune_unavailable`.
  - `pin_plan`, `dump_plan`, `_report_pins`; `--no-pin` (dry-run pins by default), hidden
    `--pin`.
  - `main()` builds one `client = get_client()` for every command.
- **`setup_auth.py`**: browser headers only, writes `AUTH_FILE`, has `test_setup_auth.py`.
- **`ketamine-infusion-playlist/protocol.json`**: `"exclude_dir": "~/.local/share/ketamine-playlist"`,
  `candidate_playlists` (3 ids), `audio_policy` incl. `arc_exclude_styles`.
- **`ketamine-infusion-playlist/SKILL.md`** hardcodes
  `PY=~/.local/share/yt-music-playlist/venv/bin/python3`,
  `ENGINE=~/.claude/skills/yt-music-playlist/scripts/build_playlist.py`,
  `KTM=~/.claude/skills/ketamine-infusion-playlist`, the exclude-list path, and
  `/tmp/ktm-plan.json`. `yt-music-playlist/SKILL.md` uses `/tmp/plan.json`.
- **`.gitignore`**: both skill dirs ignore `*.json` (ketamine un-ignores `protocol.json`).
- **Local data today** (`~/.local/share/`): `ketamine-playlist/exclude-playlists.json` (849 B),
  `exclude-tracks.json` (80 B); `yt-music-playlist/` holds `audio-features.json`,
  `audio-embeddings.json`, `voice-verdicts.json`, `lyrics-cache.json`, `catalog-cache.json`,
  `browser.json`, `models/`, `audio-tmp/`, `venv/`, plus unrelated files
  (`gemini-api-key`, `gemini_spike.py`) that must **never** be imported.
- The skills repo is **public** (`anzwhitney/personal-claude-skills`).

## External facts (re-checked 2026-12-17)

**Cloud Claude Code** (code.claude.com/docs: `cloud-environments`, `claude-code-on-the-web`,
`web-quickstart`, `settings#settings-in-cloud-sessions`):

- **Skills** load from the clone's `.claude/skills/` (and claude.ai-enabled skills), never
  from `~/.claude/skills`. Repo `extraKnownMarketplaces` are not added in Anthropic-hosted
  sessions, so plugins can't deliver these skills. Symlinked skill dirs in a clone are
  undocumented, so **move** the skills; don't symlink.
- **Multi-repo sessions exist.** From claude.ai/code, the mobile app or Desktop, "You can add
  multiple repositories to work across them in one session"; prefill with
  `https://claude.ai/code?repositories=owner/a,owner/b`. `claude --cloud` is single-repo only.
  - A multi-repo session "starts above the clones" and reads **no hooks, `env` or permission
    rules** from any repo's `.claude/settings.json`. Each repo's `CLAUDE.md` loads; the
    self-hosted docs say each repo's skills load too ("Outside a project thread, its skills
    load too"). The Anthropic-hosted table lists skills as "part of the clone" without a
    multi-repo caveat. **Unverified for Anthropic-hosted → [USER] check X1.**
  - Project threads (claude.ai "projects") may skip skills and never run repo hooks. Don't use
    project threads for this.
- **GitHub proxy.** The VM never holds the real GitHub credential; git gets a scoped
  credential that the proxy swaps. "The proxy serves GitHub API requests for the
  repositories attached to the session"; other repos get 403 `… is not enabled for this
  session`, even archives of public repos. The proxy "doesn't limit which branches a push can
  update" (it only rejects branch deletions and tag pushes). So a session can push straight to
  `main` of an attached repo unless branch protection says otherwise.
  - Private repos are reachable only if the **Claude GitHub App is installed on them** (browser
    connection) or the `/web-setup` `gh` token can see them.
  - Whether `git clone` of a private repo that is **not** attached works from a single-repo
    session is not stated; assume no (→ X2).
  - A `GH_TOKEN`/`GITHUB_TOKEN` you set is a plaintext env var; otherwise both read as
    `proxy-injected`.
- **Setup script**: set in the environment dialog (not the repo); runs as **root** on Ubuntu
  24.04 x86_64 after the clone and before Claude starts; **env vars are not set yet**; must exit
  0; cached (filesystem snapshot, script skipped) only if it finishes in ~5 min. The session
  also runs as root (`/root/.claude/...`), so `$HOME` matches.
- **SessionStart hooks** in repo `.claude/settings.json` run only in **single-repo** sessions.
  Timeout 600 s. `$CLAUDE_CODE_REMOTE=true` in cloud.
- **Env vars** (`.env` lines in the dialog) are readable by anyone using the environment.
  **Network secrets** inject one header per host, so they can't hold an OAuth refresh token
  (refresh needs the token in a POST body; the bearer expires hourly).
- **Network**: Limited (default allowlist: PyPI, GitHub, `*.googleapis.com`,
  `accounts.google.com`, `raw.githubusercontent.com`, …) plus your domains. **Not** on it:
  `music.youtube.com`, `*.youtube.com`, `*.googlevideo.com`, `*.ytimg.com`,
  `essentia.upf.edu`, `api.deezer.com`, `*.dzcdn.net`. A blocked host shows as
  `CONNECT tunnel failed, response 403`.
- **Image**: Python 3.x with pip and uv; no ffmpeg (not needed: yt-dlp fetches m4a without
  postprocessing; essentia decodes itself). Pin with `uv python install 3.13`.

**YouTube** (details and sources in `data-api-scoping.md`):

- ytmusicapi OAuth is dead (HTTP 400 since 2025-08, issue #813). Unauthenticated ytmusicapi
  reads all work locally (search, artist/album catalog, watch playlist, lyrics, `get_song`,
  `get_playlist` on unlisted ids), but **`setVideoId` is `None` unauthenticated** and
  `get_library_playlists` needs auth. Unauth from datacenter IPs is **unverified** (→ X3).
- Data API: 10,000 units/day; writes 50 units each (no batch insert); `search.list` has its own
  100 calls/day bucket (not used). A typical session (create 15 + 2 diff syncs + finalize) is
  ~1,700–2,000 units. Full-replace sync can reach ~9,000/day, so diff sync is required.
- `playlists.insert` needs the account to have a YouTube channel; with a brand account, pick
  that channel at consent.
- yt-dlp from datacenter IPs: often "Sign in to confirm you're not a bot"; untested from
  Anthropic's (→ X5). Deezer
  `api.deezer.com/search` returns `preview`, `isrc`, `duration`; preview URLs are signed and
  expire after ~15 min.

---

## Private data repo design

**Chosen: a multi-repo cloud session** with both repos attached: the public skills repo and
the private data repo. Both are cloned, both are authenticated by the GitHub proxy (so both
can push), and no extra token exists anywhere. Its costs: no repo hooks in multi-repo
sessions (so bootstrap uses the environment's setup script plus a skill-run preflight, which
work in either session shape), and the clone paths are unknown until observed (so the skills
discover the data repo instead of hardcoding a path).

Alternatives, in fallback order if [USER] checks X1/X2 fail:

- **F1: skills-repo session + PAT.** Single-repo session on the public skills repo. A
  fine-grained PAT with Contents read/write on **only** the data repo goes in env var
  `YTM_DATA_REPO_TOKEN`; preflight clones
  `https://x-access-token:$YTM_DATA_REPO_TOKEN@github.com/<owner>/<data-repo>.git` next to the
  skills clone. Costs: a plaintext GitHub token in the env (narrow, revocable) and an
  unverified question of whether the GitHub proxy passes a user-supplied git credential
  through (X2). Try a plain clone first (X2a): if the proxy happens to allow it, no PAT.
- **F2: data-repo session that pulls in the skills.** The data repo vendors the public repo
  as a submodule plus `.claude/skills/*` symlinks into it. It depends on the cloud clone
  initializing submodules and following symlinked skill dirs, both undocumented. Last resort.
- Rejected: committing data to the public repo (the user decided against it); making the
  skills repo private (decided against); network secrets (wrong shape).

### Name and layout

Repo: **`anzwhitney/personal-playlist-data`**, private (name is open question Q1; the code
takes it from one constant plus an env override). Layout:

```
personal-playlist-data/
  .ytm-data-root                 # marker file; its presence identifies the data root
  README.md                      # what this is; "written by the skills in personal-claude-skills"
  yt-music-playlist/
    lyrics-cache.json            # videoId -> has lyrics
    audio-features.json          # per-line JSON, sorted keys
    audio-embeddings.json        # per-line JSON, ~1.4 MB
    voice-verdicts.json
    plans/                       # generic-engine plans: <YYYY-MM-DD>-<slug>.json
  ketamine-infusion-playlist/
    exclude-playlists.json       # finalized session playlists (unlisted ids + names)
    exclude-tracks.json
    plans/                       # <YYYY-MM-DD>-<theme-slug>.json, pinned by dry-runs
```

Stays out of the data repo (disposable, per-machine, in `STATE_DIR`): `catalog-cache.json`
(2.6 MB, 7-day TTL, rewritten wholesale, regenerable), `models/`, `audio-tmp/`, the venv,
`browser.json`, `google-oauth.json`.

### How the skills find it

`ytm.data_root()` returns the first that holds a `.ytm-data-root` marker:

1. `$YTM_DATA_ROOT` (explicit; required to exist and carry the marker, else a clear error);
2. a sibling of the skills repo: `<parent of the skills repo root>/<YTM_DATA_REPO_NAME or
   "personal-playlist-data">`. The skills repo root is found from `Path(__file__).resolve()`
   walking up to the dir containing `.git` (a dir or a worktree `.git` file). This covers
   local `~/personal-claude-skills` and its worktrees (`~/personal-claude-skills-*`, all in
   `~`), and multi-repo cloud sessions if the clones are siblings (X1);
3. `~/<name>`;
4. none → **legacy mode**: today's paths, unchanged.

Derived paths:

- `ytm.DATA_DIR` (engine durable data) = `$YTM_DATA_DIR` if set (tests, power users), else
  `data_root()/yt-music-playlist`, else `STATE_DIR` (legacy).
- Protocol exclude lists: new protocol key `"data_subdir"`. Precedence in
  `resolve_exclude_dir`: `--exclude-dir` > `data_root()/<data_subdir>` > protocol
  `exclude_dir` (legacy). Ketamine sets `"data_subdir": "ketamine-infusion-playlist"` and
  keeps `exclude_dir` as the legacy fallback until the follow-up cleanup.
- Plans dir: `ytm.plans_dir(subdir)` = `data_root()/<subdir>/plans` or, in legacy mode,
  `/tmp`.
- **Cloud without a data root is refused for writes:** when `CLAUDE_CODE_REMOTE=true` and
  `data_root()` is None, `build_playlist.py` refuses live create/sync/finalize/add-exclude
  (exit 2, message points to `references/cloud.md`). Dry-runs still work but print a loud
  "no-reuse lists unavailable" warning. Otherwise a cloud run would silently reuse tracks.

### How writes get back (local and cloud)

- New `scripts/datarepo.sh`, two subcommands, both no-ops in legacy mode:
  - `pull`: `git -C "$ROOT" pull --rebase --autostash --quiet`. Run at preflight.
  - `save "<message>"`: if `git status --porcelain` is non-empty: `git add -A`, commit with
    the message, `git pull --rebase`, `git push`. On a rebase conflict: abort the rebase,
    leave the local commit, print what conflicted and stop (exit 3). It never force-pushes.
- **Commits go straight to the data repo's default branch** from local and cloud sessions
  (Q2). It's single-user data, the proxy allows it, and a branch-per-session would leave the
  next session reading stale exclude lists until someone merges.
- Both SKILL.md files call `datarepo.sh save` after: a live create or sync (plan with pins),
  `--finalize`, `--add-exclude`, `--add-exclude-track`, `--mark-voice`, and any analysis run
  that grew the caches. A dry-run's pins are saved at the end of the turn, not per dry-run.
- Conflict surface is small: one user, per-line JSON for caches, plan files named per
  session.

---

## Branches (stacked with `gh stack`, in order, on top of `ytm-plan-videoids-and-dryrun-pins`)

```
… B5 ytm-plan-videoids-and-dryrun-pins
   └─ C1 cloud-move-skills-into-dot-claude
       └─ C2 ytm-state-dirs-and-anon-reads
           └─ C3 ytm-data-api-client
               └─ C4 ytm-playlist-writes-via-data-api
                   └─ C5 ytm-private-data-repo
                       └─ C6 cloud-bootstrap-and-preflight
                           └─ C7 cloud-audio-preview-fallback
```

That's 7 cloud branches (the earlier count of 5 became 7 when the old Branch 2 split into
C2–C4), so 12 stacked PRs in all with the feedback stack.

Rules for implementers:

- Commit in small logical units; fold fixups into the commit that introduced the problem.
- Tests use no network and no real credentials. Never run a live create/sync/finalize, never
  call the Data API for real, never `gh repo create`, never read or write the real
  `~/.local/share/*` or a real data repo. Use `HOME=$(mktemp -d)` and the env overrides
  (`YTM_STATE_DIR`, `YTM_DATA_DIR`, `YTM_DATA_ROOT`).
- After C1, `PY=~/.local/share/yt-music-playlist/venv/bin/python3` and tests run with
  `$PY -m unittest discover -s scripts` from `.claude/skills/yt-music-playlist`.
- Steps marked **[USER]** are the user's; list them in the PR body.

### C1 `cloud-move-skills-into-dot-claude`

Goal: both skills discoverable from a clone; no behaviour change.

Files: both skill dirs, `install.sh`, `README.md`, repo `CLAUDE.md`,
`ketamine-infusion-playlist/SKILL.md`.

1. Commit the moves alone, so `git log --follow` works:
   `git mv yt-music-playlist .claude/skills/yt-music-playlist` and the same for
   `ketamine-infusion-playlist`. `claude-config/`, `plans/`, `usage-feedback/` stay at the root.
2. `install.sh`: loop over `"$REPO_DIR"/.claude/skills/*/`; drop the `claude-config` skip.
   `link()` already relinks stale symlinks.
3. `ketamine-infusion-playlist/SKILL.md`: drop the absolute cross-skill paths. Define
   `KTM=<this skill's base directory>` (say explicitly that Claude is given the base
   directory when the skill loads), `YTM=$KTM/../yt-music-playlist`,
   `ENGINE=$YTM/scripts/build_playlist.py`,
   `PY=${YTM_PY:-~/.local/share/yt-music-playlist/venv/bin/python3}`. Replace
   `$(dirname $ENGINE)` with `$YTM/scripts`.
4. Docs: `README.md` (layout, installing, project-scope symlink example, "adding a skill",
   the test command's path; note that cloud sessions load `.claude/skills/` from the pushed
   branch). Repo `CLAUDE.md`: the "Skill directories are also symlinked" line and the
   `usage-feedback/<skill-name>.md` rule still hold; update paths. Grep
   `~/.claude/skills\|yt-music-playlist/\|ketamine-infusion-playlist/` across
   `.claude/skills README.md CLAUDE.md` and fix stale paths; `plans/` keeps history wording.

Acceptance (offline):

- `find .claude/skills -maxdepth 2 -name SKILL.md` lists 2.
- `git log --follow --oneline .claude/skills/yt-music-playlist/scripts/ytm.py` shows pre-move
  history.
- `HOME=$(mktemp -d) ./install.sh` links both skills into `$HOME/.claude/skills/` pointing
  into `.claude/skills/`; a second run prints only `ok:` lines.
- No `~/.claude/skills/` string remains in either SKILL.md. Tests pass from the new location.

[USER]: after merge, `./install.sh` on the Mac, restart, check both skills load and no
duplicate skill is listed inside this repo (project copy plus user symlink to the same files).

### C2 `ytm-state-dirs-and-anon-reads`

Goal: state dirs configurable by env; every read is unauthenticated; dry-runs need no
credentials at all.

Files: `scripts/ytm.py`, `audio.py`, `build_playlist.py`, `search_tracks.py`,
`analyze_tracks.py`, `references/ytmusicapi-guide.md`, tests.

1. `ytm.py`:
   - `STATE_DIR = Path(os.environ.get("YTM_STATE_DIR") or ~/.local/share/yt-music-playlist)`
     (disposable state: auth files, `catalog-cache.json`, `models/`, `audio-tmp/`).
   - `DATA_DIR = Path(os.environ.get("YTM_DATA_DIR") or STATE_DIR)` for durable data;
     `LYRICS_CACHE_FILE` moves to `DATA_DIR`. Add `ensure_data_dir()`. (C5 adds data-root
     discovery to this default.)
   - Replace `get_client()` with:
     - `get_reader()`: `YTMusic()` with no auth. If `YTM_READ_AUTH=browser` and `AUTH_FILE`
       exists, browser auth (temporary debug hatch).
     - `get_writer()`: in this branch, a thin `BrowserWriter` around `YTMusic(AUTH_FILE)`
       exposing only the write methods the engine uses. C4 swaps the default.
     - Keep `get_client = get_reader` as an alias for one release.
2. `audio.py`: `FEATURES_CACHE_FILE`, `EMBEDDINGS_CACHE_FILE`, `VOICE_VERDICTS_FILE` move to
   `DATA_DIR`; `MODELS_DIR`, `AUDIO_TMP_DIR` stay on `STATE_DIR`.
3. `build_playlist.main()`: build the reader for every command. Build the writer **lazily**
   and only for live create, live sync, live prune and `--list-playlists`. **A dry-run never
   constructs a writer.** `cmd_*` signatures take `(reader, writer_factory, …)` or similar;
   implementer's choice, keep it simple.
4. `search_tracks.py`, `analyze_tracks.py`: `get_reader()`.
5. `references/ytmusicapi-guide.md`: an env-var table (`YTM_STATE_DIR`, `YTM_DATA_DIR`,
   `YTM_PY`, `YTM_READ_AUTH`), and "reads need no login".

Tests:

- Env dirs honoured: reload `ytm`/`audio` under `mock.patch.dict(os.environ)` with
  `importlib.reload`, then restore; or compute paths in helper functions.
- With no env vars, every path equals today's.
- `get_reader()` makes no network call on construction (patch `requests.Session.request` to
  raise).
- `cmd_plan(dry_run=True)` and `cmd_sync(dry_run=True)` on a tmp plan with a fake reader (as
  in `test_resolve.FakeClient`) and `get_writer` patched to raise: both succeed.
- Update `test_resolve.py`/`test_build_timeline.py` setUp if they patch moved constants.

Acceptance (offline): tests pass; `python -c "import ytm, audio; print(ytm.STATE_DIR,
ytm.DATA_DIR, audio.FEATURES_CACHE_FILE)"` with no env shows today's paths.

[USER]: locally, move `browser.json` aside; run a real ketamine `--dry-run` on an existing
plan. Resolution, lyrics and exclude lists work and the pins match the last authenticated
dry-run. Put `browser.json` back.

### C3 `ytm-data-api-client`

Goal: a tested Data API writer and the OAuth bootstrap. Nothing uses them yet.

Files: new `scripts/youtube_api.py`, `scripts/setup_auth.py`, `requirements.txt`, new
`requirements-setup.txt`, `references/ytmusicapi-guide.md`, new
`scripts/test_youtube_api.py`, `scripts/test_setup_auth.py`.

1. `youtube_api.py`:
   - `load_credentials()`: env `YTM_GOOGLE_OAUTH_JSON` (authorized-user JSON:
     `client_id`, `client_secret`, `refresh_token`, `token_uri`, `type`), else file
     `STATE_DIR/google-oauth.json`, else a clear error. Errors never echo values. Uses
     `google.oauth2.credentials.Credentials.from_authorized_user_info`, scope
     `https://www.googleapis.com/auth/youtube`.
   - `DataApiWriter(session)` over `google.auth.transport.requests.AuthorizedSession`.
     Methods: `list_my_playlists()`, `create(title, description, privacy)` (maps
     `"UNLISTED"` → `"unlisted"`), `list_items(pid)` → `[{item_id, videoId, position}]`
     (paginates), `insert(pid, video_id, position)` (retries 409 /
     `SERVICE_UNAVAILABLE` with backoff, 3 attempts), `delete(item_id)`,
     `move(item, position)` (resends `playlistId` + `resourceId`). **No playlist-delete
     method**, deliberately.
   - `units_used` counter; `QuotaExceeded` from 403 `quotaExceeded`/`dailyLimitExceeded`
     with "Data API quota exhausted; resets at midnight PT"; `estimate_units(ops)`;
     `channel_title()` via `channels.list(mine=true)`.
2. `setup_auth.py`: `--google CLIENT_SECRET.json` (lazy-imports `google_auth_oauthlib`, with
   an install hint), running `InstalledAppFlow…run_local_server(port=0,
   access_type="offline", prompt="consent")`, writing `google-oauth.json` mode 0600 and
   printing the channel title. `--verify-google` (2 units: `channels.list`,
   `playlists.list`). `--print-env` prints `YTM_GOOGLE_OAUTH_JSON=<compact JSON>` plus a
   warning that it's a YouTube-account credential. Browser setup stays.
3. `requirements.txt`: `google-auth>=2.30`. `requirements-setup.txt`: `google-auth-oauthlib`.
4. Guide section "Google OAuth for playlist writes": create a GCP project; enable YouTube Data
   API v3; Auth Platform: External, add yourself as test user, **Publish app** (or "Personal
   mode" if offered); Desktop OAuth client, download JSON; `setup_auth.py --google path.json`
   (pick the channel YTM uses); `--print-env` for cloud. Cover the 7-day Testing trap,
   revocation at myaccount.google.com/permissions, `invalid_grant`, and the quota table.

Tests (mock `AuthorizedSession.request`): request bodies for create/insert-with-position/
delete/update; `list_items` pagination; 403 quota mapping; unit accounting; creds JSON round
trip; malformed env raises without the value; `--print-env` output round-trips through
`json.loads`.

Acceptance (offline): tests pass; `setup_auth.py --help` lists `--google`.

[USER]: console setup + `setup_auth.py --google …`; `--verify-google` prints the right
channel. Then in a REPL: `DataApiWriter.create("ytm-api-test", "", "UNLISTED")`, insert 2 ATV
videoIds. Open it in **YouTube Music** (app and web): listed in Library, items show as songs
and play ad-free. Delete it in YTM.

### C4 `ytm-playlist-writes-via-data-api`

Goal: every live write goes through the Data API; sync is diff-based; costs shown.

Files: `scripts/build_playlist.py`, `scripts/ytm.py` (`get_writer`), both SKILL.md,
`references/ytmusicapi-guide.md`, new `scripts/test_sync_ops.py`, tests.

1. `get_writer()`: `YTM_WRITER` = `dataapi` (default) → `DataApiWriter`; `browser` →
   `BrowserWriter` (same interface: `create`, `list_items`, `insert`, `delete`, `move`,
   `list_my_playlists`, mapping `item_id` ↔ `setVideoId`). Temporary; see Decision 1.
2. **create** (`cmd_plan` live): `writer.create`, `insert` each videoId in order, then
   `list_items` to verify order and repair with `move`. Print
   `Data API units used: N (≈M% of 10,000/day)`.
3. **sync**: pure `plan_sync_ops(current_items, target_ids) -> list[op]`: keep a longest
   common subsequence in place; delete items not in the target and surplus duplicates; insert
   missing ones at their target position; move misplaced ones.
   - Dry-run reads the current playlist via the **reader** (no item ids needed to print
     ops by videoId) and prints the op list plus the unit estimate. Still credential-free.
   - Live: `writer.list_items` (1 unit), compute ops, apply, verify, repair.
   - `--full-replace` keeps today's algorithm as an escape hatch.
   - Replace `_add_items_with_retry` with the writer's retrying `insert`.
4. **prune-unavailable**: detect with the reader (`isAvailable`); map videoId → item id with
   `writer.list_items`; delete. **list-playlists**: `writer.list_my_playlists()`.
   **finalize / add-exclude**: title from the reader; no writer.
5. Warn (don't block) before writing when `estimate > YTM_QUOTA_WARN_UNITS` (default 5000).
6. `--show` prints `videoId`; drop the `setVideoId` column and its help text. SKILL.md files
   and the guide: edits go through the plan plus `--sync` (dry-run first); remove
   "setVideoId, needed for editing".

Tests (fake writer recording ops): `plan_sync_ops` for identical → none; one swap → 1 delete
+ 1 insert; reorder only → moves; duplicates; empty current → all inserts; empty target → all
deletes; applying the ops to the current list yields the target (property-style loop over a
few random cases with a fixed seed). Create inserts in order. Dry-run never touches the
writer. Estimate equals ops × 50 (+1 for the list). `YTM_WRITER=browser` makes the old
ytmusicapi calls.

Acceptance (offline): tests pass; `--help` documents `--full-replace`; `YTM_WRITER` and
`YTM_QUOTA_WARN_UNITS` documented.

[USER], local, Data API:

1. Ketamine dry-run, then create a throwaway "Ketamine — API test" playlist; it appears in YTM
   in order.
2. Change 2 tracks in the plan; `--sync --dry-run` shows ~4 ops, ~200 units.
3. Live sync; `--show` matches the plan.
4. Cloud console quota page shows about the predicted units.
5. Delete the playlist in YTM.

### C5 `ytm-private-data-repo`

Goal: durable user data lives in the private data repo, found automatically; legacy paths keep
working until the user migrates.

Files: `scripts/ytm.py`, `scripts/build_playlist.py`, new `scripts/datarepo.sh`, new
`scripts/import_local_data.py`, `ketamine-infusion-playlist/protocol.json` and `SKILL.md`,
`yt-music-playlist/SKILL.md`, `references/exclude-lists.md` (or wherever exclude lists are
documented), `references/protocol-config.md`, `references/audio-analysis.md`,
`ketamine-infusion-playlist/references/curation-notes.md`, new `references/data-repo.md`,
repo `CLAUDE.md`, tests.

1. `ytm.py`: `DATA_REPO_NAME = os.environ.get("YTM_DATA_REPO_NAME") or "personal-playlist-data"`;
   `data_root()` exactly as in "How the skills find it"; `DATA_DIR` default becomes
   `data_root()/yt-music-playlist` when found; `plans_dir(subdir)`. Discovery runs once at
   import; tests reload.
2. `build_playlist.py`:
   - `resolve_exclude_dir`: `--exclude-dir` > `data_root()/protocol["data_subdir"]` >
     protocol `exclude_dir`. Print which source won on `--list-exclude-tracks` and in the
     dry-run header (`exclude lists: <path> (data repo)` / `(legacy)`).
   - The cloud-without-data-root refusal for live writes, and the dry-run warning.
   - New `parse_playlist_id(arg)`: pull `list=` out of any `music.youtube.com` /
     `youtube.com` URL, pass bare ids through, reject anything else. Use it for
     `--add-exclude`, `--remove-exclude`, `--finalize`, `--sync`, `--show`,
     `--check-availability`, `--prune-unavailable` (phone sessions paste share links).
3. `ketamine-infusion-playlist/protocol.json`: add `"data_subdir": "ketamine-infusion-playlist"`;
   keep `exclude_dir` as the legacy fallback.
4. `datarepo.sh pull|save "<msg>"` as designed above. It finds the root by asking Python
   (`$PY -c 'import ytm; print(ytm.data_root() or "")'` with `scripts/` on `sys.path`), so
   there's one discovery rule. Exit 0 with a one-line "legacy mode, nothing to do" when there's
   no data root.
5. `import_local_data.py --to DATA_ROOT [--dry-run]`: copies **only** the allowlisted files
   (`~/.local/share/ketamine-playlist/exclude-{playlists,tracks}.json` →
   `ketamine-infusion-playlist/`; `~/.local/share/yt-music-playlist/{lyrics-cache,audio-features,
   audio-embeddings,voice-verdicts}.json` → `yt-music-playlist/`), writes `.ytm-data-root` and a
   README if missing, refuses to overwrite a differing file without `--force`, prints a
   summary. It never runs git; the user commits. Source dirs overridable (`--from-state`,
   `--from-exclude`) for tests.
6. SKILL.md changes:
   - Ketamine: plans go to `$(…plans_dir)` → `<data root>/ketamine-infusion-playlist/plans/
     <YYYY-MM-DD>-<theme-slug>.json` (legacy: `/tmp/ktm-plan.json`); remove the hardcoded
     exclude-list path; after create/sync/finalize/add-exclude run `datarepo.sh save "…"`.
   - Generic engine: same for `yt-music-playlist/plans/`, `--mark-voice`, and analysis runs
     that grew the caches.
   - Both: preflight runs `datarepo.sh pull` (C6 wraps this into `preflight.sh`).
7. `references/data-repo.md`: purpose, layout, discovery order, env vars
   (`YTM_DATA_ROOT`, `YTM_DATA_REPO_NAME`, `YTM_DATA_DIR`), commit policy, and the [USER]
   setup commands below. Repo `CLAUDE.md`: one line saying personal playlist data lives in
   the private data repo, is committed straight to its default branch, and must never be
   committed here.
8. `curation-notes.md`: the "audio cache of the machine that analyzed them" wording becomes
   "in the data repo's audio cache, shared by every machine and cloud session that has it".

Tests:

- `data_root()`: env wins (and a missing marker raises); sibling discovery from a fake skills
  tree in a tmp dir (with `.git` as a dir and as a worktree file); `~/<name>` via patched
  `HOME`; none → `None`, and `DATA_DIR == STATE_DIR`.
- `resolve_exclude_dir` precedence on the real `protocol.json` with a tmp data root and
  without one (legacy path returned).
- Cloud refusal: `CLAUDE_CODE_REMOTE=true`, no data root, live `cmd_plan` exits 2 before any
  writer is built; dry-run prints the warning.
- `parse_playlist_id`: URL with extra params, `music.youtube.com` URL, bare id, garbage.
- `datarepo.sh` against a tmp repo with a local bare remote: `save` commits and pushes; a
  clean tree is a no-op; a conflicting remote commit makes it exit 3 with no rebase left in
  progress. (Skip if `git` is missing.)
- `import_local_data.py` on tmp source dirs: copies only the allowlist (a stray
  `gemini-api-key` in the source is **not** copied), `--dry-run` writes nothing, a differing
  target without `--force` is refused.

Acceptance (offline): tests pass; `git check-ignore -v` shows nothing new became tracked in
the skills repo; no real `~/.local/share` or real data repo was touched.

[USER] steps (outward-facing; the implementer writes them into the PR body and
`references/data-repo.md`, but does **not** run them):

```bash
# 1. Create the private repo and clone it next to the skills repo
gh repo create anzwhitney/personal-playlist-data --private \
  --description "Private data for personal-claude-skills playlist skills"
git clone git@github.com:anzwhitney/personal-playlist-data.git ~/personal-playlist-data
# 2. Import existing local data (dry-run first, then for real)
PY=~/.local/share/yt-music-playlist/venv/bin/python3
S=~/personal-claude-skills/.claude/skills/yt-music-playlist/scripts   # or the worktree path
$PY $S/import_local_data.py --to ~/personal-playlist-data --dry-run
$PY $S/import_local_data.py --to ~/personal-playlist-data
cd ~/personal-playlist-data && git add -A && git commit -m "Import local playlist data" && git push -u origin HEAD
# 3. Let cloud sessions reach it: install the Claude GitHub App on this repo
#    (github.com/apps/claude/installations/new → only select repositories → add it),
#    unless you connected GitHub with /web-setup.
```

Then locally: a ketamine `--dry-run` header shows `exclude lists: …/personal-playlist-data/
ketamine-infusion-playlist (data repo)` and drops prior-session tracks; analysis columns
appear for cached tracks. Keep `~/.local/share/ketamine-playlist` until the follow-up
cleanup.

### C6 `cloud-bootstrap-and-preflight`

Goal: one committed script provisions the venv, deps and models; one preflight makes any
session (local, single-repo cloud, multi-repo cloud) ready and reports what's missing. Works
without repo hooks, because multi-repo sessions don't run them.

Files: `.claude/skills/yt-music-playlist/scripts/cloud/setup.sh`,
`.claude/skills/yt-music-playlist/scripts/cloud/preflight.sh`, new
`references/cloud.md`, the "Preflight" step of both SKILL.md files.

1. `setup.sh` (idempotent, `set -euo pipefail`, runs as root or as the user, paths relative to
   its own dir):
   - `VENV=${YTM_VENV:-$HOME/.local/share/yt-music-playlist/venv}`. If `$VENV/bin/python3`
     is missing or not 3.13: `uv python install 3.13 && uv venv --python 3.13 "$VENV"`;
     fall back to `python3.13 -m venv`.
   - `uv pip install --python "$VENV/bin/python3" -r requirements.txt`.
   - Unless `YTM_SETUP_NO_AUDIO=1`: install `requirements-audio.txt` if `import essentia`
     fails, then `audio.ensure_models()`.
   - Print what was done or skipped; exit 0.
2. `preflight.sh` (what SKILL.md runs first, every session):
   - If the venv or a requirement is missing, run `setup.sh` (minutes on a cache miss; tell the
     user it's happening).
   - Data repo: if `data_root()` is None and `CLAUDE_CODE_REMOTE=true` and
     `YTM_DATA_REPO_TOKEN` is set, clone the data repo next to the skills repo with it
     (fallback F1); else run `datarepo.sh pull`.
   - One status line, never printing secret values: venv OK/MISSING, audio OK/OFF, data root
     `<path>`/LEGACY/MISSING-IN-CLOUD, `YTM_GOOGLE_OAUTH_JSON` set/MISSING (cloud) or
     `google-oauth.json` present/MISSING (local), writer backend, and in cloud two reachability
     probes: `music.youtube.com` (must not be `CONNECT … 403`) and `youtube.googleapis.com`.
     Print the allowlist hint on a CONNECT 403.
   - Exit non-zero only if the venv can't be built.
3. SKILL.md "Preflight" (both skills): run `bash <yt-music-playlist dir>/scripts/cloud/preflight.sh`
   first. In cloud, don't attempt interactive auth; on MISSING credentials or a CONNECT 403,
   stop and point to `references/cloud.md`. A cloud session with MISSING data root may curate
   and dry-run but must not create/sync/finalize.
4. `references/cloud.md` (runbook): the UI steps below, the security caveat, the env-var
   table (`YTM_GOOGLE_OAUTH_JSON`, `YTM_DATA_ROOT`, `YTM_DATA_REPO_NAME`,
   `YTM_DATA_REPO_TOKEN` (F1 only), `YTM_PY`, `YTM_WRITER`, `YTM_QUOTA_WARN_UNITS`,
   `YTM_SETUP_NO_AUDIO`), the quota table, the [USER] verification list, and troubleshooting:
   CONNECT 403; `invalid_grant` (token revoked/expired: re-run `setup_auth.py --google`
   locally, update the env var); `quotaExceeded`; yt-dlp bot check; "data root MISSING" (start
   the session with both repos, or set `YTM_DATA_ROOT`); data-repo push rejected (branch
   protection).
5. No repo `.claude/settings.json` hook in this stack: preflight covers single- and
   multi-repo sessions alike, and a hook would only duplicate it. (Add one later if the user
   wants zero-latency setup in single-repo sessions.)

Acceptance (offline):

- `bash -n` on both scripts; `shellcheck` clean if installed.
- `HOME=$(mktemp -d) YTM_SETUP_NO_AUDIO=1 bash setup.sh` builds a venv and installs
  `requirements.txt` (needs PyPI; fine locally, allow a few minutes); a second run is a fast
  no-op.
- `HOME=<that tmp> CLAUDE_CODE_REMOTE=true bash preflight.sh` with no data root and no creds
  prints `data root MISSING-IN-CLOUD` and `YTM_GOOGLE_OAUTH_JSON MISSING`, exits 0.
- With `YTM_DATA_ROOT` pointed at a tmp data repo with a bare remote, preflight pulls.

### C7 `cloud-audio-preview-fallback`

Goal: uncached tracks still get analyzed in cloud when YouTube blocks yt-dlp.

Files: `scripts/audio.py`, `scripts/build_playlist.py` (audio checks),
`references/audio-analysis.md`, tests.

1. `fetch_audio`: try yt-dlp in cloud too, honouring `SSL_CERT_FILE` (a proxy's CA). If the
   error contains "Sign in to confirm" / "not a bot", raise `BotCheckError` without retries.
2. `fetch_preview(label, duration_seconds)`: query
   `https://api.deezer.com/search?q=artist:"A" track:"T"`, falling back to a plain query; take
   the first result that passes `match.match_track` against the label **and** is within ±5 s
   of the YTM duration; download the signed `preview` URL immediately into `AUDIO_TMP_DIR`
   using `_download_context()`; never store the URL.
3. `Analyzer.analyze()`: on `BotCheckError`, or any `fetch_audio` failure unless
   `YTM_AUDIO_PREVIEW_FALLBACK=0`, try `fetch_preview`. Store `source="preview"` and **omit**
   `loud_start`, `loud_end`, `loud_contour`. No match → raise as today. A later `--refresh`
   where yt-dlp works replaces it with `source="full"`. `YTM_FORCE_PREVIEW=1` forces the
   preview path (debug).
4. `audio.transition` and build_playlist's audio checks skip loudness-edge comparisons when
   either side is `source="preview"` and print `(preview: edges not checked)`; voice,
   arousal, mood, bpm and key still apply and say "preview".
5. Table output and `audio-analysis.md` mark preview rows and explain the caveats. Preview
   features land in the data repo's caches like any other, so `datarepo.sh save` after
   analysis applies.

Tests (no network; mock `urllib`/`requests` for Deezer search and download, mock
`Analyzer.analyze_file`): duration mismatch → no preview; preview features lack the edge
keys; `transition()` handles missing edges; a bot-check error falls back with no retry sleeps
(patch `time.sleep`).

Acceptance (offline): tests pass. Optional locally: `YTM_FORCE_PREVIEW=1` on one uncached
track gives `source="preview"`.

[USER] in cloud: one uncached track: does yt-dlp fail, and is Deezer reachable from the
datacenter?

---

## Manual / UI steps (claude.ai/code → environment settings; not committable)

Create a **personal** environment named e.g. `playlists` (never organization-shared).

1. **Network access:** Limited, "Allow package managers" checked, plus allowed domains:
   `music.youtube.com`, `*.youtube.com` (ytmusicapi reads; yt-dlp); `*.googlevideo.com`,
   `*.ytimg.com` (yt-dlp media); `essentia.upf.edu` (models); `api.deezer.com`, `*.dzcdn.net`
   (previews). `*.googleapis.com` (Data API, OAuth refresh), PyPI and GitHub are default.
   Note any extra host seen in a CONNECT 403 during verification.
2. **Environment variables:**
   - The `YTM_GOOGLE_OAUTH_JSON=...` line that `setup_auth.py --print-env` prints, run on your
     own computer after the Google consent (required for writes).
   - `YTM_DATA_ROOT=<path>` only if X1 shows the clones aren't siblings.
   - `YTM_DATA_REPO_TOKEN=<fine-grained PAT>` only under fallback F1.
3. **Setup script** (saves minutes per session through the snapshot cache; the path is found
   because env vars aren't set yet and clone paths aren't documented):

   ```bash
   #!/bin/bash
   s=$(find / -maxdepth 6 -path '*/.claude/skills/yt-music-playlist/scripts/cloud/setup.sh' \
         -not -path '/proc/*' 2>/dev/null | head -1)
   [ -n "$s" ] && bash "$s" || true
   ```

   After X1, replace the `find` with the observed path.
4. **GitHub:** the Claude GitHub App must be installed on `personal-playlist-data` (private)
   unless GitHub is connected via `/web-setup`. Consider branch protection on the skills repo's
   `main` (the proxy doesn't restrict which branches a session pushes); leave the data repo's
   default branch unprotected so data saves can push.
5. **Starting a session:** from claude.ai/code, the mobile app or Desktop, select **both**
   repositories (skills repo first), or bookmark
   `https://claude.ai/code?repositories=anzwhitney/personal-claude-skills,anzwhitney/personal-playlist-data&environment=playlists`.
   Not `claude --cloud` (single-repo), not a project thread.

## Verification [USER]

Cloud checks, first session (each has a fallback):

- **X1 multi-repo shape.** In a two-repo session: `pwd`, `ls ..`, and the skills list. Pass:
  both skills listed and the clones are siblings (preflight reports a data-repo root).
  - Skills not listed → fall back to F1 (single-repo on the skills repo).
  - Not siblings → set `YTM_DATA_ROOT` to the observed path and fix the setup script path.
- **X2 data access in a single-repo session** (only needed if X1 fails): (a)
  `git ls-remote https://github.com/anzwhitney/personal-playlist-data` from a skills-repo-only
  session; if it works, preflight's plain clone suffices. (b) Otherwise create a fine-grained
  PAT (Contents read/write, only that repo, expiry ≤ 1 year), set `YTM_DATA_REPO_TOKEN`,
  rerun preflight. If (b) fails too, use F2 or keep live writes local.
- **X3 unauth ytmusicapi from a datacenter IP.** `search_tracks.py "Max Cooper - Penrose
  Tiling"` and a ketamine `--dry-run`. Fallback if blocked: curate and dry-run locally, run
  only pinned-plan creates/syncs in cloud (reads then need `get_playlist` + lookups, so this
  is degraded; report it).
- **X4 writes.** `--list-playlists` (Data API) works; create a throwaway playlist, `--sync`,
  `--finalize`; it shows in YTM; `datarepo.sh save` pushed to the data repo's default branch
  (fallback if rejected: push a branch and fast-forward locally). Then delete the throwaway in
  YTM and revert its exclude entry.
- **X5 audio.** `YTM_AUDIO_PREVIEW_FALLBACK=0 analyze_tracks.py` on 5-10 uncached tracks: how
  many get a full analysis, and what reason do the rest give? Then without the variable: the
  preview fallback works (C7). If full downloads are mostly blocked, build the home worker
  (Follow-ups).
- **X6 caching.** A second session reuses the setup-script snapshot (preflight reports venv
  OK in seconds). A session a week later: writes still work (production-mode token).

Local checks are listed per branch (C1, C2, C3, C4, C5).

## Security caveat (surface to the user)

- **The write credential is for the user's real Google account.** `YTM_GOOGLE_OAUTH_JSON`
  holds a refresh token with scope `auth/youtube`. It can manage that account's whole YouTube
  presence: create, edit and delete any playlist, upload and delete videos, comment,
  subscribe. It **cannot** reach Gmail, Drive or the rest of the Google account. The skill's
  writer has no playlist-delete method and only edits playlists it is told to, but the token
  itself isn't limited that way.
- **Storage.** Cloud environment variables are plaintext and readable by anyone who can use the
  environment, and by any code the session runs (including anything a prompt injection from
  fetched track metadata or lyrics talks the agent into). Network secrets can't hold it.
  Mitigations: keep the environment **personal**, never organization-shared; don't add
  unrelated repos or tools to it; the local copy is a 0600 file.
- **Revocation.** myaccount.google.com/permissions → remove the app; that kills the refresh
  token without signing out anywhere. Then re-run `setup_auth.py --google` locally and update
  the env var. Unused for 6 months, the token expires by itself.
- **Data.** Personal data now lives only in the private data repo; the skills repo stays
  public and must not receive it (repo `CLAUDE.md` says so). Already public and unchanged by
  this stack: the three `candidate_playlists` ids in `protocol.json` (moving them to the data
  repo is a possible follow-up). A fine-grained PAT, if fallback F1 is used, is another
  plaintext env var: limit it to the data repo, Contents only, with an expiry.
- **Browser cookies** (`browser.json`, `YTM_WRITER=browser`) remain a **local-only**,
  full-Google-account credential until the follow-up cleanup. Never put them in a cloud env.

## Follow-ups (not in this stack)

- After the C3/C4/X4 checks pass: delete the browser-cookie writer, `browser.json` handling,
  `setup_auth.py`'s header-paste flow, `YTM_READ_AUTH`, the `get_client` alias, the protocol's
  legacy `exclude_dir`, and the `~/.local/share/ketamine-playlist` fallback.
- **Full-track analysis in cloud, if X5 shows yt-dlp is blocked: a home worker.** Edge and
  transition checks need whole tracks, and the fix for a blocked IP is a home one. A cloud
  session commits the videoIds it needs to a queue in the data repo; a background job on the
  user's computer polls it, runs the existing analyzer there, and pushes the features back; the
  session waits, then pulls. No new credential or open port; needs that computer awake (previews
  otherwise). Considered instead:
  - PO tokens (bgutil): its README says they don't get past IP-based login checks.
  - Account cookies: a full Google credential in a plaintext env var, and yt-dlp warns the
    account can be banned.
  - A paid residential proxy: would have to be chained through the session's own proxy, which
    reportedly allows only HTTPS on 443; adds cost and another credential.
  - Remote Control: already works, with nothing to build, but the whole session runs at home.
- Optional: move `candidate_playlists` into the data repo; add a single-repo SessionStart hook
  if preflight latency annoys.

## Resolved questions

1. Data repo name: `anzwhitney/personal-playlist-data` (env `YTM_DATA_REPO_NAME` overrides).
2. Data commits go straight to the data repo's default branch.

## Implementation deviations (recorded while implementing)

- Writer interface gained `add_all`/`delete_all`; `delete` takes the item dict. The browser
  fallback keeps batch adds and full-replace syncs (`diff_sync=False`) and skips order
  verification, because its reads lag its writes.
- The LCS diff lives in its own module, `scripts/sync_ops.py`.
- The Data API base is `https://www.googleapis.com/youtube/v3`, so preflight probes
  `www.googleapis.com`, not `youtube.googleapis.com`.
- setup.sh accepts any existing Python 3.10-3.13 venv (the user's is 3.11) instead of rebuilding
  anything that isn't 3.13, and falls back to `python3.1x -m venv` without uv.
- Preflight's token clone (F1) uses a git credential helper that reads `YTM_DATA_REPO_TOKEN`
  from the env, so no secret is written to `.git/config`; owner override `YTM_DATA_REPO_OWNER`.
- Preview features also drop `voice_segments` (timestamps in a 30 s excerpt are meaningless).
- The cloud refusal applies only when the exclude lists would come from a protocol's legacy
  `exclude_dir`; an explicit `--exclude-dir` is allowed.

## User steps, in order

1. **Google Cloud OAuth client** (once, browser): follow `ytmusicapi-guide.md`, "Google OAuth
   for playlist writes": create a project, enable YouTube Data API v3, configure the consent
   screen as External and **publish to production**, create a Desktop OAuth client, download
   its JSON.
2. **Venv deps** (local): `~/.local/share/yt-music-playlist/venv/bin/pip install -r
   requirements.txt -r requirements-setup.txt` (adds google-auth, google-auth-oauthlib), or
   `bash .claude/skills/yt-music-playlist/scripts/cloud/setup.sh`.
3. **Consent** (local): `$PY scripts/setup_auth.py --google CLIENT_SECRET.json`, then
   `--verify-google`, then `--print-env` for the cloud env var.
4. **Data repo**: the commands in `references/data-repo.md` "Setup" (gh repo create, clone to
   `~/personal-playlist-data`, `import_local_data.py --dry-run` then for real, commit, push,
   install the Claude GitHub App on it).
5. **After merge**: run `./install.sh` from the main checkout (`~/personal-claude-skills`), since
   skills moved to `.claude/skills/` and the `~/.claude/skills` symlinks must be repointed.
   Don't run it from a worktree.
6. **Cloud environment**: the "Manual / UI steps" above (`references/cloud.md` has the same).
7. **Verification**: X1-X6 above, plus a local ketamine `--dry-run` showing
   `exclude lists: ... (data repo)`.
