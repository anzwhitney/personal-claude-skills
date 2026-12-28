---
name: review-loop
description: Review a PR or a whole stack once, fix the findings as one batch, check the fixes once, and report.
argument-hint: "[PR or branch] [simplify] [security] [evals]"
disable-model-invocation: true
---

# Review loop

One review, one batch of fixes, one check of the fixes. Another full review would always find something
more, so stop there. The goal is simpler code and skills that work, not zero findings.

**Target:** $ARGUMENTS

With no PR or branch named, use the current branch. If it's part of a stack, review the whole stack as
one change, from `main` to the top branch. Note the top branch's SHA as `<before>`.

## 1. Review

Run the reviews that fit the content, in parallel. Each is read-only and runs in a fresh subagent,
because you're a poor judge of what you just wrote.

- **Code:** the `code-review` skill at `medium`, with `--stack` for a stack.
- **Skills, CLAUDE.md and other agent instructions:** the `writing-for-agents` skill as a rubric, on the
  whole of each changed file. Ask for problems that would change what an agent does, each with the line and
  what would go wrong, and for text that could be cut or said more simply.

These cost more, so run them only if I name them:
- `simplify`: the `simplify` skill, reporting its proposals instead of applying them.
- `security`: the `security-review` skill.
- `evals`: `skill-creator` test tasks for a changed skill, run again after the fixes.

## 2. Decide, before editing anything

Wait for every review, then check each finding against the code. Group the real ones by cause, and
choose one outcome per group:

1. **Restate or delete** the code or text that caused them. This is the default: several edge cases in
   one place usually mean the rule or design there is wrong, and a simpler one makes them impossible.
2. **Patch** a real problem that stands alone.
3. **Decline** what's wrong, unlikely or not worth the added complexity.

A skill should end up no longer than it started.

## 3. Fix

Make all the fixes, each on the branch of the PR that owns the code, then rebase the stack once. Leave a
newer `main` out of that rebase, so step 4 sees only your fixes. Add a regression test for each bug. Run
the tests on every branch you changed or rebased, because each PR has to work without the ones above it.

## 4. Check the fixes

Have one fresh subagent review only `git diff <before> <top branch>`. It reports only what would crash,
lose data, give wrong results or make an agent do something I haven't allowed. Fix what's simple and
real, rerun the tests, and leave the rest for the report. Don't review again.

## 5. Report

Push, update the PR descriptions, then tell me in chat:
- what changed, by cause
- what you declined, with a one-line reason each
- what's still open and needs my decision
