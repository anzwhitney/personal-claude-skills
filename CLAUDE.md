# Starting a coding task
- Load the `git-workflow` skill before any git or `gh` operation. All work happens
  on a logically-named branch, except the tiny changes that skill sends straight to
  `main` and the feedback files below. The skill puts that branch in a fresh
  worktree; this repo's exception, for changes under `claude-config/`, is ONLY that
  the branch lives in the main checkout instead of a separate worktree. Nothing else
  about the workflow changes.
  - Why the exception: `claude-config/` files are live-symlinked into `~/.claude`
    (CLAUDE.md, settings.json, statusline-command.sh), so they can only be tested
    via their live effect on the running Claude session — a worktree's copies
    would not be the loaded config.
  - So: create a new descriptively-named branch in the main checkout (unless it is
    already on a non-main branch whose name/history continue this work). Confirm
    the checkout is on `main` before branching, to avoid clobbering another
    agent's in-progress work.
- The commit-as-you-go rule applies in full here — commit in small logical units
  as you work, never in one lump at the end. This repo grants no exception to it.
- Skills live in `.claude/skills/<skill-name>/`, and `install.sh` also symlinks
  them into `~/.claude/skills/`, but the worktree exception does NOT extend to
  them: an agent can test-run a skill from its worktree-local copy, so skill
  changes follow the normal worktree rule.

# Feedback on skills
- Feedback on a skill in this repo (it misled you, lacked something, or a script
  misbehaved) goes in `usage-feedback/<skill-name>.md`, committed straight to `main`.
  Don't send it to a coordinator session or a `~/.claude/skill-feedback/` file.
- Each file lists open feedback first and a `## Resolved` section at the end.
  The PR that fixes an entry replaces it with a one-line pointer there: what
  was wrong, the date it was reported, and the PR number(s), e.g. `- Bare
  videoIds in plans were searched (2026-12-03): #22`. That pointer is the one
  feedback edit made on the PR's branch instead of `main`. An entry that's only
  partly fixed stays open, with a note on what's left. The full report stays in
  git history.

# Personal data
- This repo is public. Personal playlist data (exclude lists, plans, voice
  verdicts, audio caches) lives in the private `personal-playlist-data` repo,
  is committed straight to its default branch (`datarepo.sh save`), and must
  never be committed here.
