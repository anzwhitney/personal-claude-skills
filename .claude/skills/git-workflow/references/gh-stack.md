# Stacked PRs with `gh stack`

A stack is a line of branches, each based on the one below it, with one PR per branch:
`main <- parser <- cli <- docs`. The **bottom** is next to `main` and merges first. Use the official
extension (`gh extension install github/gh-stack`), not hand-made PR chains: without a stack on
GitHub, the stack UI doesn't appear.

**Update it first:** run `gh extension upgrade stack` before your first stack operation of a session.
This file was written for v0.3.0. On any other version, check commands against
`gh stack <command> --help`, and trust the help. If this file is wrong, open a PR in
`personal-claude-skills` that corrects it, unless one is already open, and give me that to review.

For anything not covered here, see GitHub's
[own agent skill](https://github.com/github/gh-stack/tree/main/skills/gh-stack).

## Avoid the interactive screens

Agents hang in these, so always use the form on the left:

| Use | Not |
|---|---|
| `gh stack view --json`, or `--short` | `gh stack view` |
| `gh stack submit --auto` | `gh stack submit` |
| `gh stack init <branch>`, `add <branch>`, `checkout <target>` | the same with no argument |
| `gh stack up`, `down`, `top`, `bottom` | `gh stack switch` |
| `unstack`, then `init` (see Restructure) | `gh stack modify` |

## Create

In the task's new worktree (see SKILL.md):

```bash
gh stack init parser            # adopts the branch if it exists; --base <branch> for another trunk
git add ... && git commit       # one or more commits
gh stack add cli                # next layer; only works from the top of the stack
git add ... && git commit
```

- `init` with several branches that already exist adopts them, bottom to top.
- `add` carries uncommitted changes onto the new branch, so commit first.
- Name branches yourself, and don't use `add -m`, which makes up a name.

## Open the PRs

`submit --auto` writes its own titles and descriptions, so create drafts, fix the text, then mark
them ready:

```bash
gh stack submit --auto                              # push everything, open draft PRs, link the stack
gh pr edit <n> --title "..." --body-file <file>     # for each PR, following SKILL.md
gh stack submit --auto --open                       # mark them ready for review
gh stack view --json                                # check the order and PR numbers
```

To put PRs that already exist into a stack, list them bottom to top: `gh stack link 41 42 43`.

## Change a lower layer

Make each change on the branch that owns the code. Before any `rebase` or `sync`, compare every layer
with GitHub as in SKILL.md's "Pushing safely": these commands can overwrite my rewrites.

```bash
gh stack checkout parser        # or down / bottom
git add ... && git commit       # or --fixup, then autosquash as in SKILL.md
gh stack rebase --upstack       # replay the layers above; --no-trunk leaves main out of it
gh stack push                   # update the existing PRs
```

- `push` doesn't check that layers are up to date, so always rebase first.
- Run the tests on every layer you changed or rebased, not just the top. Each PR has to work without
  the ones above it.
- `push` never opens PRs. After adding a layer, go through [Open the PRs](#open-the-prs) again for
  the new one.

## Update from main, or after a merge

- **From main:** `gh stack rebase` fetches and rebases the whole stack. Test every layer, then
  `gh stack push`.
- **After a merge:** `gh stack sync` also handles merged layers, including squash merges, and refreshes
  the PRs on GitHub. It pushes before you can test, so test the remaining layers straight after. Then
  clean up as in SKILL.md's "After a merge", not with `--prune`, which skips those checks.

If the local and GitHub stacks disagree, `sync` changes nothing but can still exit 0, so look for
`Sync aborted` in its output. To keep GitHub's version, run `gh stack unstack --local`, then
`gh stack checkout <pr-number>`.

## Conflicts

`rebase` stops at a conflict with exit code 3. Fix the files, `git add` them, then run
`gh stack rebase --continue` (not `git rebase --continue`). `--abort` puts every branch back. `sync`
undoes itself on a conflict: run `gh stack rebase` to reach it and fix it. Then test the layers and run
`gh stack push`.

## Worktrees

`rebase` and `sync` also update layers checked out in other worktrees, but refuse if one has uncommitted
changes. Those may be another agent's, so leave them alone. To work on a layer that's checked out
elsewhere, go to its worktree: `gh stack checkout <branch> --print-path`.

## Restructure

There's no non-interactive way to reorder, insert or drop a layer. Take the stack apart and rebuild
it; branches and PRs survive. To insert `new-layer` above `parser`:

```bash
gh stack unstack                         # removes the grouping, locally and on GitHub
git switch -c new-layer parser           # then commit the new layer's changes
gh stack init parser new-layer cli docs  # the new order, bottom to top
gh stack rebase                          # makes each branch contain the one below
gh stack submit --auto                   # fixes PR bases and links the stack again
```

Then finish the new PR as in [Open the PRs](#open-the-prs).

To reorder or drop a layer, note each branch's SHA, move the commits bottom to top with
`git rebase --onto <new-parent> <old-parent-sha> <branch>`, and only then run the block above, without
its `git switch` line.

## Merge, only when I ask

`gh stack merge <pr-number> --yes --merge` merges that PR and every unmerged one below it, all or
nothing. If I named only the upper one, list the PRs below it and get my OK first. Always name the
method, or it reuses the last one; match how the repo's past PRs were merged. Don't use `gh pr merge`
on a stacked PR. Then sync and clean up as in
[Update from main, or after a merge](#update-from-main-or-after-a-merge).
