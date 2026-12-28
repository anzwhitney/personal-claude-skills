---
name: git-workflow
description: Anz's rules for git and GitHub - when to commit to main or open a PR, worktrees and branches, commit messages, PR scope and descriptions, stacked PRs with `gh stack`, review feedback and cleanup. Load it before the first git or gh operation of a session, read-only ones included, and before starting any coding task, in every repo.
---

# Git workflow

"I" and "me" are Anz, the user. A repo's own guide wins on conventions, such as branch names and commit
style, but not on what needs my OK, force-pushing, deleting or privacy.

## Straight to main, or a PR?

Commit straight to `main` only when **all** of these hold. Otherwise, or if you aren't sure, open a PR.
- I personally own the repo: `gh repo view --json owner -q .owner.login` matches
  `gh api user -q .login`. A fork's upstream isn't mine.
- I asked for this specific change.
- It's a line or two, with nothing ambiguous and no implementation decisions to make.

Make the change in a temporary worktree, so nothing else in the main checkout gets published:
`git fetch`, `git worktree add --detach <dir> origin/main`, commit, `git push origin HEAD:main`, then
remove the worktree.

## Starting work

- Start each coding task on a new branch from an up-to-date `origin/main`, in a fresh worktree. Stay
  where you are only if the current branch is clearly for this task, or the session already has its own
  unused worktree.
- Name the branch for what it changes (`ytm-parallel-lookups`, not `fixes` or `claude/xyz`).
- Other agents and I may be working in the same repo, so leave alone changes you didn't make.
- If parts of the work depend on each other, plan a stack now; splitting it later is much more work.
  Read [references/gh-stack.md](references/gh-stack.md) before doing anything with a stack.

## Commits

- Commit as you go, one small logical unit at a time, each working by itself. Stage files by name.
- **Top line:** clear and concise, for a future reader scanning the log to find out what changed when:
  `Look up pinned videoIds in parallel`, not `Address feedback` or `Update ytm.py`.
- **Body:** optional. Add the why, or more about what changed, if it helps that same reader. Leave out
  the story of your session: failed attempts, test output, run results.
- End with the model that did the work: `Co-Authored-By: Claude <model, e.g. Opus 5.6> <noreply@anthropic.com>`.
- Before pushing, tidy the branch so its history reads as a clear narrative. Squash a typo or syntax
  fix into the commit that introduced it: `git commit --fixup=<sha>`, then
  `GIT_SEQUENCE_EDITOR=: git rebase -i --autosquash <base>`, where `<base>` is the merge base with the
  PR's base branch. Keep a genuine logic fix as its own commit, so both the bug and the fix are on record.

## Pull requests

**Scope:** one purpose per PR. If the title needs an "and", it's probably two. PRs that depend on
each other go in a stack; independent ones each branch from `main`.

**Title:** same rule as a commit's top line.

**Description:** short, and about the change as it is now:
- **What** changed, and **why**.
- **What to focus on** in review: the risky, subtle or debatable parts, and any decision you made
  that I might not agree with.
- **How it was tested**, and what wasn't tested.

**Leave out:**
- Where the PR sits in its stack. GitHub's stack UI shows that.
- History that isn't in the final code: abandoned approaches, bugs you introduced and fixed along
  the way, PRs this replaces. If a rejected alternative matters to the review, give it as a reason
  for the current design.
- A file-by-file retelling of the diff.

End with this footer in place of the default one, naming every model that did the work, subagents
included:

```markdown
<sub>🤖 Generated with [Claude Code](https://claude.com/claude-code) using Claude <model></sub>
```

Pass the description with `--body-file`, so the shell doesn't mangle backticks.

**Keep it current:** every time you push to an open PR, reread its title and description against the
full diff, and fix whatever is no longer true or is now missing, testing included. In a stack, do this
for every PR whose diff changed.

**Opening and merging:** in my repos, push the branch and open the PR, ready for review, when the
work is finished and tested. In anyone else's repo, first show me the exact text and get my OK. I do
the merging: never merge or turn on auto-merge unless I ask.

## Review feedback

- Read all of it: reviews and conversation comments (`gh pr view <n> --json reviews,comments`), and
  the unresolved inline threads:
  ```bash
  gh api graphql -F owner='{owner}' -F repo='{repo}' -F n=<n> -f query='
    query($owner:String!,$repo:String!,$n:Int!){repository(owner:$owner,name:$repo){pullRequest(number:$n){
      reviewThreads(first:100){nodes{isResolved path line comments(first:50){nodes{author{login} createdAt body}}}}}}}' \
    -q '.data.repository.pullRequest.reviewThreads.nodes[] | select(.isResolved | not)'
  ```
- Act only on my comments. Tell me about anyone else's and let me decide.
- Make each change on the branch that owns the code. If you disagree with a comment, say so.
- A question isn't a change request. Answer it in our chat, not on the PR, where it would post under my
  name. Change the code only if the answer shows it should change.

## Pushing safely

- Rewriting your own unmerged branch is fine, with `--force-with-lease`. Never rewrite `main` or a branch
  someone else has commits on.
- I sometimes squash, split or rebase commits myself. Before rewriting a branch, `git fetch` and compare
  it with `origin/<branch>`. If they differ in a way you didn't cause, start from GitHub's version.
- Commits, PRs and comments in a public repo are public. Keep secrets, personal data, my email
  address and local paths out of them.

## After a merge

- `git fetch --prune`, then fast-forward the local `main` without switching any checkout's branch.
- In my repos, delete each fully merged branch, local and remote, and its worktree, without asking.
  Fully merged means a merged PR's `headRefOid` is the branch's current SHA, both locally and on GitHub.
  First make sure nothing else would be lost:
  - ignored files in the worktree, other than caches (`git status --short --ignored`), which `git
    worktree remove` deletes without a warning
  - an open PR based on the branch (`gh pr list --base <branch>`), which GitHub may close
  - a session started in the worktree (`lsof -a -d cwd -c claude -Fn`)
- Ask before removing anything else.
