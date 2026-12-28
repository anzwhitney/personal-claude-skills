# The private data repo

This skills repo is public. Everything personal the playlist skills accumulate lives in a
separate **private** repo, `anzwhitney/personal-playlist-data`, so it follows the user to every
machine and cloud session without being published:

```
personal-playlist-data/
  .ytm-data-root                 # marker: its presence identifies the data root
  README.md
  yt-music-playlist/
    lyrics-cache.json  audio-features.json  audio-embeddings.json  voice-verdicts.json
    plans/                       # <YYYY-MM-DD>-<slug>.json
    audio-queue/                 # tracks waiting for a full analysis at home
  <data_subdir>/                 # one per consuming skill, named in its protocol
    exclude-playlists.json  exclude-tracks.json  candidate-playlists.json
    plans/
```

Disposable per-machine state stays in `STATE_DIR` (`~/.local/share/yt-music-playlist`): auth
files, `catalog-cache.json`, audio `models/` and `audio-tmp/`, the venv.

## How the skills find it

`ytm.data_root()` returns the first of these that holds a `.ytm-data-root` file:

1. `$YTM_DATA_ROOT`. It must carry the marker; if not, scripts stop with an error.
2. A sibling of the skills checkout: `<parent of the skills repo>/<name>`. Covers
   `~/personal-claude-skills` and its worktrees, and cloud sessions that clone both repos side
   by side.
3. `~/<name>`.

`<name>` is `$YTM_DATA_REPO_NAME`, default `personal-playlist-data`. If none is found the skills
run in **legacy mode**: data stays in the old `~/.local/share` paths, plans go to `/tmp`, and
`datarepo.sh` does nothing.

| Env var | Effect |
|---|---|
| `YTM_DATA_ROOT` | Use exactly this data root. |
| `YTM_DATA_REPO_NAME` | The directory name looked for in steps 2 and 3. |
| `YTM_DATA_DIR` | Override just the engine's cache dir (default `<data root>/yt-music-playlist`). |

What goes where:

- Engine caches and voice verdicts: `<data root>/yt-music-playlist/`.
- Exclude lists and candidate pools: `<data root>/<protocol "data_subdir">/`. `--exclude-dir`
  still overrides it, and the protocol's `exclude_dir` is the legacy fallback.
- Plans: `ytm.plans_dir(subdir)`, i.e. `<data root>/<subdir>/plans/`.
- In a cloud session (`CLAUDE_CODE_REMOTE=true`) with no data root, live creates, syncs and
  exclude-list edits that would rely on a legacy per-machine path are refused (exit 2).
  Dry-runs warn and go on.

## Saving

`scripts/datarepo.sh` keeps it in sync:

- `datarepo.sh pull` at session start.
- `datarepo.sh save "<message>"` after a live create or sync, `--finalize`, exclude-list or pool edits,
  `--mark-voice`, or an analysis run that grew the caches or queued tracks. It commits everything, rebases onto
  the remote and pushes, **straight to the data repo's default branch**: it's single-user data,
  and a branch per session would leave the next session reading stale exclude lists.
- Cloud sessions check the data repo out on a `claude/...` branch with no upstream. Both commands
  first switch it to the default branch, keeping uncommitted edits. If that branch already has its
  own commits they say so and don't switch; merge those by hand.
- The home worker (`audio-analysis.md`, "The home worker") also commits here, as "playlist home
  worker": full analyses, `audio-queue/failed.json`, and finished requests removed.
- The caches and voice verdicts merge **by videoId** instead of by line, so two machines that both
  added tracks don't conflict. `datarepo.sh` registers the merge driver
  (`scripts/merge_keyed.py`) in the clone's own git config; a `git pull` run by hand uses it too,
  once `datarepo.sh` has run there. If both sides changed the same cached track, the remote's
  version wins. If both changed the same voice verdict, that's a conflict for the user.
- Why the driver isn't set up in the data repo itself: git never takes a merge driver's command from
  a repo's files, only from each clone's config, so a cloned repo can't make git run code. The
  file-to-driver mapping could be committed there as `.gitattributes`, but it would do nothing
  without that config, so it lives in `.git/info/attributes` next to it. Without them, git falls
  back to its usual line merge.
- It never force-pushes. On a rebase conflict it aborts the rebase, keeps the local commit,
  names the conflicting files and exits 3; merge by hand in the data repo.

## Setup (once, by the user)

```bash
# 1. Create the private repo and clone it next to the skills repo
gh repo create anzwhitney/personal-playlist-data --private \
  --description "Private data for personal-claude-skills playlist skills"
git clone git@github.com:anzwhitney/personal-playlist-data.git ~/personal-playlist-data

# 2. Import existing local data: dry-run first, then for real. It copies only the exclude
#    lists, lyrics cache, audio caches and voice verdicts (never auth files or keys), writes
#    the marker and a README, and never runs git. The last two options are for one consuming
#    skill's exclude lists: its protocol's exclude_dir and data_subdir. Leave them out if you
#    have none, or repeat the command for each skill.
PY=~/.local/share/yt-music-playlist/venv/bin/python3
S=~/personal-claude-skills/.claude/skills/yt-music-playlist/scripts
$PY $S/import_local_data.py --to ~/personal-playlist-data \
  --from-exclude ~/.local/share/my-skill --data-subdir my-skill --dry-run    # then without --dry-run
cd ~/personal-playlist-data && git status && git add -A \
  && git commit -m "Import local playlist data" && git push -u origin HEAD

# 3. Let cloud sessions reach it: install the Claude GitHub App on this repo
#    (https://github.com/apps/claude/installations/new -> Only select repositories -> add it),
#    unless GitHub is already connected for all repositories.
```

Check it locally: a `--dry-run` with the skill's protocol prints
`exclude lists: ~/personal-playlist-data/<data_subdir> (data repo)` and still drops tracks from
earlier playlists. Keep the old `exclude_dir` until a follow-up removes the legacy paths.
