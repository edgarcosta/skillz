---
name: review-queue
description: Audit requested pull requests, prepare small fixes and review drafts, and collect the maintainer's next actions.
disable-model-invocation: true
---

# Review queue

Help contributors get their pull requests reviewed while keeping the maintainer's attention for decisions that need it.
Run only when the user invokes this skill, optionally with pull request numbers to restrict the queue.
Nothing is pushed, posted, approved, or merged during the run.

Read `local.md` beside this file when present.
Without it, obtain the checkout, GitHub repository, base remote, base branch, and shared bead prefix from the user.
Follow the repository's instructions for worktrees, tests, writing, and handbacks.
The script below is `python3 <this directory>/scripts/review-queue.py`, abbreviated `review-queue`.
Its exit codes are 0 for success, 1 for a moved head, and 2 for an incomplete audit, invalid input, or an operational failure.

## Queue and ownership

Before starting, ensure `_worktrees/` is ignored in the checkout; if needed, add `_worktrees/` to its `.git/info/exclude`.

1. Run `review-queue start --checkout <path> --repo <owner/repo> --remote <name> --branch <branch> --bead-prefix <prefix>`.
   Add `--comment-only <login>` for each author whose fixes should stay with them.
   It fetches the base and creates a routine worktree nested in the checkout, with a unique run directory.
2. Run `review-queue queue <run> [numbers]`, then `review-queue plan <run>`.
   Candidates include current review requests and every open `pr-review` bead, even after GitHub removes a review request.
   Draft pull requests stay in the queue.
   Each touched PR has one shared `<prefix>-<number>` bead, claimed atomically under the run's unique actor.
   Skip any PR another actor holds, naming the holder; age alone never releases a claim.
   A PR waiting for the maintainer stays skipped until its escalation label is removed.
3. Read `plan.json`.
   Audit new heads and author replies, and prepare a ping for an unanswered comment after two weeks.
   Repeat pending handbacks from their saved run instead of auditing them again.
   Closed or merged PRs have their beads closed.
   Claims, findings, and pending actions live in beads; run files hold working copies.

## Audit

Dispatch at most three PR audit workers at a time.
For each `audit` action, use the complete bare task from `review-queue prompt <run> <number>`.
The worker runs audit-changes, which uses review-protocol for snapshots, briefs, independent finders, and validation.
Use dispatching-agents and its local fleet-pick binding for worker selection; without a binding, use the harness's agents at the appropriate tier.
Finder prompts carry the public PR evidence and applicable repository rules, without queue notes or private rulings.

A full audit is the default.
A fast audit can establish a blocking defect; choosing a small fix or an approval also requires full coverage and top-tier correctness.
Read the audit report and its review-protocol run evidence before writing `<run>/pr-<number>-audit.json`:

```json
{
  "head": "audited SHA",
  "finders": {"compliance-1": "complete", "compliance-2": "complete", "diff-first": "complete", "correctness": "complete"},
  "correctness_top": true,
  "math_triggered": false,
  "gaps": [],
  "findings": [{"severity": "medium", "title": "Confirmed defect"}]
}
```

Use `failed` for failed finders, list every coverage gap, and add `math-finder` when mathematical rigor was triggered.
Only independently confirmed defects belong in `findings`; unresolved design questions remain questions in the report.
An audit whose finder lanes all failed remains pending, even when its findings list is empty.
A coverage gap with no confirmed blocker also remains pending: `record <run> <number> failed` releases the claim without marking the head handled.
A failed dispatch follows dispatching-agents' retry rule; any remaining failure is a reported gap.

## Outcome

Choose one outcome after reading all confirmed findings:

- **Escalate** high-severity, mathematical, or design findings needing the maintainer's judgment.
  `record <run> <number> escalate` saves the full report text inside the PR bead and marks it waiting for the maintainer.
  It also stages a request-changes draft when there is a confirmed blocking defect.
  An unresolved design question stays a question and alone never earns a request-changes review.
- **Request changes** for a confirmed medium defect that cannot be fixed within the small-fix boundary.
  A confirmed medium defect blocks approval.
- **Small fix** only for tests, release notes, documentation, comments, or style, with no production behaviour change or design decision.
  The author must allow maintainer edits, have a live fork, and be outside the comment-only list.
  A stacked PR gets a comment or a blocking review, with its base named; it gets no fix or merge.
  Create the nested fix worktree with `fix-worktree <run> <number>` and make one commit on the audited head.
  Build there and run the tests the commit adds or changes, following the repository's rules.
  If a new regression test fails on that head, return the defect to the author; leave production code to them, even for a one-line fix.
  A fresh reviewer checks the commit independently before handback and writes `<run>/pr-<number>-fix-review.json`:
  `{"base": "audited SHA", "head": "fix SHA", "scope": ["tests"], "resolved_findings": ["Confirmed finding title"], "blocking_findings": []}`.
  Scope entries must be `tests`, `release-notes`, `documentation`, `comments`, or `style`.
  The reviewer names every original blocker resolved by the fix; remaining blockers return to the author.
  The script pins the handback to this exact checked commit.
  If the build, worker, or independent check fails, draft a review with the failure and confirmed defect instead.
- **Clean** means no confirmed medium/high defect and no unchecked coverage gap.
  Low findings can remain nonblocking notes.
  Run `record <run> <number> clean`; the script alone decides approval eligibility from the diff.
  An eligible PR gets the CI-wait, approve, and head-pinned merge chain.
  Other clean PRs are listed for the maintainer to inspect without an approval command.
- **Ping** means a friendly reminder drafted after two unanswered weeks, using the bead's earlier findings.

Approval eligibility is deliberately conservative.
The classifier accepts editorial comment edits in C-style source files, with unchanged code and a small vocabulary of nonmathematical words.
The approval chain almost never fires: even ordinary content words fall outside that vocabulary.
It rejects drafts, stacked PRs, changed public names or contracts, mathematical content, added tests, and every uncertain case.
Those clean PRs still receive their audit and a request for the maintainer's look.

## Review and handback

Write `<run>/pr-<number>-comment.md` for every proposed post.
Use writing-for-humans and its checker for review bodies and commit messages.
The body names the audited head, then numbers confirmed findings with their location, impact, and trigger.
Put public-name and argument/return-contract defects first, and nonblocking notes last.
State open design questions as questions.
Name any missing coverage in plain words.
Cite only repository-tracked documents, checked with `git ls-files`; an undocumented preference is nonblocking.
Keep the full findings and proposed review text in the PR bead so another worktree can read them without access to the queue's files.

Run `record <run> <number> <outcome>` to save a draft and release this run's claim.
Use `commit` for the small-fix outcome and `comment` for a nonblocking review.
Record escalation once; its confirmed-blocker draft uses the `request-changes` handback outcome.
Then run `handback <run> <number> <outcome> --post <comment|request-changes>`.
It checks the live head and prints a resumable command for the maintainer's machine.
The `apply` command is exclusively that owner action; the queue never executes it.
Request-changes outcomes select the blocking review automatically; `--post` cannot weaken that verdict.
It rechecks the claim and saved draft, pushes a fix only when still missing, posts the review, and records each completed effect.
After a successful fix push and a failed comment, resuming posts the comment alone.
Before retrying a failed post it checks GitHub for the exact saved body by the authenticated user since draft creation.
A moved head gets no action; the next run audits it again.
Posted comments and pings defer the bead two weeks; a new head or author reply clears the wait.

Write `<run>/summary.md` accounting for each queued PR, with its link, author, audited head, severity, outcome, report, and pending action.
List every skip, failure, and coverage gap.
For multiple owner actions use handback-tracker, following its page or Markdown workflow.
A single PR's handback can stay inline under the user's standing rules.
State this limitation: sessions that work without claiming the shared PR bead are invisible to the queue.
Finish with `release-run <run>` to release any remaining claims held by this run.
Use the saved run directory when resuming after an interruption; this leaves other actors' claims intact.
The run is complete when every candidate has an outcome or a pending reason, and all its claims are released.
