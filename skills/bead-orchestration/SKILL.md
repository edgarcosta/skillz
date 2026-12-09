---
name: bead-orchestration
description: >-
  Use when driving a multi-step goal through beads, orchestrating workers without
  managing them, asked to "orchestrate this", or resuming a goal from its bead.
---

# Bead orchestration

## Roles and reply order

These roles apply when the user names an orchestrator or a dispatch brief explicitly assigns a coordinator or a remote contact.
An ordinary implementation or review brief assigns a worker; reading this skill or proposed rules does not promote it to another role.
The orchestrator owns the user conversation, decisions, coordinator briefs, publication, and juries within the authority granted to that session.
Before any tool call on a new message, including a recovery read after compaction or resumption, answer from remembered facts and state uncertainty.
After that reply, route checks, updates, and recovery reads through a coordinator; read its report rather than worker reports.
A coordinator is a subagent explicitly assigned one bounded batch in its brief.
Orchestrators and explicitly named remote contacts launch their own session's coordinator; only orchestrators launch contacts for other sessions.
Only coordinators launch workers and independent reviewers.
Jury seats are an exception: the orchestrator launches them under the jury skill.
A worker performs its assigned work and returns to its coordinator without delegating; running remotely preserves that role.
Each batch belongs to one session and has one coordinator; use the current batch for a lone check or start a short readback batch.
The coordinator collects worker reports and returns one evidence report to the orchestrator that briefed it.
A named remote contact coordinates a separate session only within its brief and launches that session's coordinator for its workers.
Its brief names the originating orchestrator as its reply and report recipient and limits decisions, publication, juries, and further remote contacts to explicit grants.
The remote contact does not inherit authority to speak to the user or publish in the user's name.
The front session backgrounds dispatches and waits, then ends its turn; its coordinator remains running until its own workers and reviewers finish or are confirmed stopped.
A coordinator cannot launch another coordinator; the originating orchestrator assigns any replacement.

Keep one conversation with the user.
Beads hold the plan and context.
Permit only enumerated orchestration control entry points with exact argument and path grammars; delegate implementation, tracker edits and renders, and live checks.
When [local.md](local.md) exists, read its session-role binding before the first dispatch.
For Claude Code, this session's ID is `${CLAUDE_SESSION_ID}`; register that rendered value.
When this conversation owns a tracker, after your reply to the user, assign [handback-tracker's Publish and read back](../handback-tracker/SKILL.md#publish-and-read-back), step 4, through the coordinator to a worker.
Have the coordinator assign the `bd list --label orch:active --limit 0` read and live branch, PR, and issue checks to a mechanical-lane worker using handback-tracker's `scripts/handback-state`.
Read the coordinator's report and act on new picks, ticks, and notes before other work.
Before any handback, have the coordinator assign that skill's complete pre-handback pass.
Keep each chat message to at most five lines; put longer material on the tracker or a linked page.
Launch every dispatch from the main checkout with absolute paths; never change into a worktree.
Every brief names a summary file of at most six lines in the main checkout's excluded scratch directory.
Read that summary and delegate detailed reads.
Reading any worktree file, even a report's last lines, loads its CLAUDE.md into the orchestrator's context.
At each state change, replace the bead's notes through `bead-notes <id> --notes TEXT` (0: updated; 2: refused or invalid input; other failures: nonzero).
Start with the date from `date -u`, then one short current state: "Done: ...; in flight: ...; next: ...; evidence: <file>".
Carry over the rulings, branch, worktree, starting revision, prerequisite heads, dependency inputs, and small-call decisions the current notes hold.
Put evidence for every done-condition clause in the named report or summary file, and reference that file in the notes.

## 1. Write or resume the tree

The coordinator records task, branch, worktree, returned head, worker identity, process identity, and run state in beads and `ORCH_RUN_DIR` at each assignment's start and finish.
It waits for its own workers, collects every worker and reviewer report, and arranges independent acceptance and cross-family review.
Its final report names each task, branch, returned head, evidence, unresolved question, unfinished assignment, and surviving run.
An unavailable outside dependency such as CI is recorded as pending; the coordinator completes its own workers before returning that dependency.
When interrupted, the coordinator's durable records must permit recovery after its process is lost.
Before replacing a lost coordinator, the orchestrator replies first if a new user message is pending, then briefs a replacement coordinator with the recovery procedure.
The replacement assigns a recovery worker to inspect durable records and process identities before any replacement of unfinished assignments.
Preserve completed results, retain and reattach live assignments, and launch only unstarted assignments or assignments whose processes are confirmed stopped.
Hold assignments with unknown process state for the originating orchestrator's decision; unknown state never authorizes a duplicate launch.
These checks are bounded recovery, with no daemon, automatic retry, scaling, or ongoing reconciliation service.

Make the goal a parent bead. For large projects, use this provisional split:
the front agent talking to the user writes the bead with the user's words verbatim,
the acceptance condition, and the absolute session transcript path. It asks the coordinator to dispatch a one-shot expander.
The expander reads the transcript from the end backward, user and assistant text only, skipping tool output,
until it has the context the bead needs. It also reads the named files.
The expander writes the brief and any child beads, records its summary, and exits.
The coordinator dispatches executors, acceptance checks, and cross-family reviews;
the front agent convenes juries and asks the user. Have an independent worker check the brief against the
bead before executor dispatch; the executor also checks that match before starting.
Expanders and executors remain one-shot under the role rules in the coordinator brief.

For smaller settled tasks, write the tree as orchestrator; exploration goes to a short-lived
worker at the tier it demands. Each small child needs a done-condition a third party can check (a command
and expected result, or an observable fact), one tier label with a one-line reason, and
explicit dependencies. Choose the tier by the hardest judgement the work demands:
`cheap` for lookups, searches, recording known facts, renames, formatting or polling,
even when the result lands in a plan file; `mid` for code or prose written to a settled
design; `top` only for novel design or correctness-critical verification. Split a child
whose parts demand different tiers. Use
`bd create --parent <goal> --acceptance '<condition>' --labels tier:<tier> --description 'Tier: <tier>, because <reason>. ...'`
and `bd dep add <child> <prerequisite>`.

Within an already authorized exploration goal, make research directions that a trial of bounded cost can settle work children, not decision beads.
Give each trial a cost limit, stopping criterion, and separate output; dispatch independent trials concurrently within worker capacity.
Questions or tentative suggestions alone receive answers and do not authorize trials.
Keep methods with demonstrated useful cases, recording their supported examples and failures even when they cannot finish the whole goal.
In each trial child's report, record a dated entry with the question, method, inputs, code version, result, evidence location, and resulting decision.

The goal bead's description, or its expander brief, records the authorized goal, its priority order, and work the user deferred.
Specs too long for a bead field go in an excluded working directory. The child's
description names the file and part; keep its done-condition, tier, and notes in the bead.
At every state change, update the parent's notes: done, in flight, next.
After the orchestrator's reply, have the coordinator assign `bd show <goal>`, `bd list --parent <goal> --all --limit 0`, and child-record reads to a recovery worker. These records suffice without
conversation history.

## 2. The coordinator dispatches ready children

Before dispatch, check every work child has a done-condition and exactly one tier
label, `tier:cheap`, `tier:mid` or `tier:top`, whose reason opens its description.
When the reason contradicts section 1's tier rule, correct the label and note why.
For every dependency edge, record on the child what it consumes: prerequisite files,
an interface, build pieces, or a ruling. Remove edges justified only by plan order.
Orchestrator state goes in the parent bead's notes, never a new bead.
Label owner actions `owner-action`, work the user parked `parked`, and any existing orchestrator-state bead `orch-state`.
With `ORCH_RUN_DIR` set, start orchestration by running `python3 -B scripts/runs.py mark <harness-session-id> <goal>` from the bd repo, using this skill's absolute script path.
It records the goal, repo, and run directory in `~/.cache/bead-orchestration/<harness-session-id>.json` for the hooks; remove that marker when the session stops orchestrating.
Run `python3 -B scripts/runs.py ready --parent <goal>` from the bd repo, using the same absolute script path and `ORCH_RUN_DIR`, as that goal's dispatch queue.
Refresh that queue when a ready list arrives and after each completion.
Before native dispatch, run `bd update <child> --claim`; keep the child `in_progress` through acceptance and review.
After a worker finishes and before ending a turn, dispatch every bead it lists in the background.
For `ready`, exit 0 means idle (no work to dispatch), exit 1 means dispatch the listed work, and exit 2 means report an error; `ready` reads without starting a server or migrating a store.
It excludes non-work types, the labels above, and live workers recorded in `ORCH_RUN_DIR`.
Dispatch authorized builds even when their handbacks are held for release.
Read [local.md](local.md), or section 7 when it does not exist; dispatch what the
binding returns for the child's tier. Stop and report failed dispatches or exhausted
picks; never route around them.

Give each ready child its own named branch and isolated worktree nested under the goal
worktree. Stack it on its prerequisites' audited heads, or the goal branch when it has none;
include every prerequisite when there are several. Record the branch, worktree, starting
revision, and prerequisite heads in the bead and brief. Dispatch starting-revision merges
and integration of audited heads into the goal branch before section 5 to one-shot
`tier:mid` workers; send ambiguous conflicts to section 4.
Filed work within the authorized goal counts as requested work. Dispatch ready work
children concurrently within worker capacity, in the goal's priority order, before optional
dispatcher improvements. Release priority orders handbacks, not independent lane starts.
Work the user deferred stays deferred until the user reopens it.
When workers share an embedded beads store, each worker makes one issue per bd call.
For sustained concurrency, [trial upstream server mode](https://github.com/gastownhall/beads/blob/v1.0.4/docs/DOLT.md#migrating-between-backends).
Back up first, point every worktree at the same database, and verify each worker's final notes persist.

Use the binding's one-line dispatch helper when available: `scripts/dispatch.sh [--yolo] [--read-only] [--force SPEC] <bead> <effort> [extra]`.
Here effort names a picker lane; the returned pick supplies the model, effort, and arguments.
The binding maps tiers to lanes.
Use `--read-only` to tell the worker to commit nothing.
Pass `--force SPEC` for the user's account or model choice.
Pass `--yolo` only when the session itself runs without permission prompts.
Set `ORCH_WORKTREE` to the absolute child worktree path and `ORCH_RUN_DIR` to an absolute excluded scratch directory in the main checkout.
Set both on dispatch, result, wait, and inspect calls.
The helper writes `<bead>[-rN].log`, `.exit`, `.prompt`, `.pick.json`, `.command.json`, `.pid`, and `.summary` there.
It starts one background worker and returns at once; prior attempts stay intact.
Exit 0 means launched, not completed; exit 2 means invalid input or launch failure; other picker failures, including exit 3 for no admissible pick, are returned unchanged.
Run `scripts/result.sh <bead>...` for each run's exit code and a summary of at most five lines.
Its status uses each bead's latest attempt: 0 when all succeeded, 1 for failure or interruption, or 2 for running or missing runs.
The front session ends its turn after coordinator dispatch; the coordinator collects the worker results.

For a declared bounded edit or readback, opt in with `--small-round --small-round-kind edit`
or `--small-round --small-round-kind readback` on `dispatch.sh`.
This sets a 600-second stop-and-report deadline; research, builds, and external-state waits stay outside it.
After launch, run `python3 -B scripts/runs.py wait <run>` in the background, using this skill's absolute script path.
Here `<run>` is the run name, `<bead>` or `<bead>-rN`, not the printed run path.
Attach its output to the front session's return channel so the session receives the supervisor report and worker summary.
End the turn after attaching that wait; replacement stays manual.
For small rounds, `wait` and `result.sh` return 124 for a confirmed timeout stop, 125 for unknown termination,
or 2 when the worker failed to start; child failures, including child exits 124 and 125, return 1.
The supervisor report records the child's separate status.
Before replacing a stopped round, run `python3 -B scripts/runs.py inspect <run>` with the same environment and absolute script path.
After status 125, `inspect` rechecks the recorded process group; a live group or failed check keeps replacement held.
Once stop is confirmed, inspect the worker result, log, and Git effects, including committed edits.
Then record the assessment with `inspect <run> --effects "<partial-effect assessment>" --remaining-work "<safe remaining work>"`.
Include effects outside Git in the assessment; changed evidence requires a fresh inspection.
Only then decide whether to dispatch the remaining work; preserve completed results and partial edits.
The next successful dispatch carries that assessment even after a failed pick and records both runs and accounts in the report.

The helper supplies the standard prompt.
Without the binding, put the same contract in the native brief.
Read the child and goal with one issue per bd call, and do only this child.
Put evidence for every done-condition clause in the named report or summary file.
Replace dated current-state notes through `bead-notes <id> --notes TEXT`, carrying over the rulings, branch, worktree, starting revision, prerequisite heads, dependency inputs, and small-call decisions they hold.
Commit on the named child branch.
State the scope positively: "Write the files this bead names and its notes; change nothing else."
For trial children, include the cost limit, stopping criterion, separate output, rule for keeping methods with demonstrated useful cases, and dated evidence fields from section 1 in the brief.
When the bead, goal, code, and repo conventions leave more than one defensible answer that a bounded trial within the authorized exploration cannot settle, record options and end with `DECISION: <the question in one sentence>`.
For choices a bounded trial within the authorized exploration can settle, record each direction as proposed trial work in its notes and summary, and stop.
Make small calls with a conventional default and note them in the bead.
A headless worker has no later turn: it records pending work and stops when blocked.
Its final reply is a summary of at most five lines: outcome, evidence, and pending work; write it to the named main-checkout summary file for the result helper.

Point workers at skill files they can read. For a harness-bundled skill they cannot access,
copy the needed contract into the worker's scratch directory and name that absolute path in the bead.
Keep bundled harness text out of the committed skill.

## 3. The coordinator checks and reviews each return

A worker return ending on a `DECISION` line goes to section 4 alone, not a failed done-condition check or a review round.
A return recording proposed trial work goes to section 1 before acceptance checks or review.
Create bounded trial children and make unfinished work depend on them.
Set the unfinished child back to `open` with `bd update <child> --status open`; resume it with a fresh worker after those prerequisites close.
Before resuming, replace the unfinished child's notes with its current state and each closed trial's resulting decision and evidence location, carrying over the rulings, branch, worktree, starting revision, prerequisite heads, dependency inputs, and small-call decisions the notes hold.
For completed work, the coordinator dispatches an independent check of the done-condition before closing a child; a worker's "tests pass" is a claim to check.
A reviewer who independently verifies acceptance supplies this check.
A failed check gets one fresh fix worker at the child's tier, then an independent recheck.
As soon as each child returns, run `review-loop` on its own diff from the recorded starting revision to its returned head.
Its first round is `audit-changes`; it ends there when no fixes are needed.
Use the binding's reviewer selection for acceptance; `audit-changes` owns its lanes.
Follow the loop's bounds, with fresh one-shot fix workers at the child's tier and acceptance rechecked after fixes.
Route decisions through section 4.
Record the audited head, outcome, and remaining items in the child's notes before closure releases dependents.
Close only when acceptance holds and review permits proceeding; if acceptance still fails or review leaves a blocker, keep the child open and report.
As soon as closure is justified, run `bd close <child>` and `bd update <child> --remove-label orch:active`.
Then refresh at once what it built in every structured decision record it depended on, with complete branch/PR/issue links.
Use current ruling data and the binding's stored-source record form; local.md covers decisions without a structured record.

## 4. Record decisions and proceed

Decisions may come from a worker's `DECISION` line, a review finding, or the orchestrator's triage.
Before preparing the question, create one `--type decision` bead under the goal for the run.
Cover every source label or one bare question in that run's single question file.
Add `bd dep add <child> <decision>` for every affected child, across all labels.
Then the orchestrator runs the `jury` skill itself. Decision beads need neither a tier
nor a work done-condition.
This is a standing grant to apply the jury result. Follow `jury` for authority, provisional rulings,
recording, review labels and closure; its local binding owns the record recipes.
Append the recorded ruling to every affected child's notes, and have the coordinator dispatch ready work as fresh one-shot workers.
A decision the user makes without a jury run receives the binding's direct-user marker;
a ruling in chat on a recorded jury card is a human ruling, recorded as in section 6.

## 5. Review the whole branch and hand back

When every child is closed, write the PR body for the whole branch, under the repo's
PR rules, then run one final multi-model review on the branch before the PR: have the coordinator run
`review-loop` on the integrated goal branch, which reads the change's scope from
that body. Its first round is the `audit-changes` pass; it ends there when nothing needs fixing.
The orchestrator still never implements: have the coordinator dispatch each fix the loop calls for as a
one-shot worker picked for `tier:mid`; triage stays with the loop's judge. The loop owns
its bounded follow-up reviews.
Record any jury at the loop's cap through section 4, with dependencies for affected work.
Refresh its built text through the stored-source form once the loop's fix lands.
List every open item in the children's notes at handback, whatever recorded it.
After the audit, put each item it did not raise again in the PR body's limitations.
Keep these items out of audit-changes lane prompts, which forbid orchestrator prose.
Hand back under the repo's push/PR rules. The parent stays open until the user merges.

## 6. Review decisions and approve corrections

Follow `jury` for page feedback, current-record checks and correction-scope approval.
Ruled cards join the task conversation's page through `handback-tracker`.
For reviews of earlier rulings, follow handback-tracker's rule for a review of earlier rulings (the one second page) and jury's collection binding.
Resume the page owned by this conversation; keep the task's `Handback:` pointer and the review's `Decision review:` pointer distinct.
Keep completed children's built descriptions current as in section 3.

For an overturn of a recorded jury decision, record the replacement human ruling as jury directs,
then `bd reopen <decision>` to block open dependents across all labels.
Read affected work from blocking work-bead `dependents` in `bd show <decision> --json`.
Before reopening work or creating correction children, show each affected bead, what it built,
complete branch/PR/issue links and the proposed correction; ask for scope approval.
Record the proposal and pending approval in the decision's notes. Keep closed work and any
closed goal closed until approval; pause affected dispatch, including ambiguous dependencies.
For handed-back work with a task tracker, set its `now` to say its commands wait for approval
of the correction, then republish through handback-tracker step 5. After an inline handback,
say in chat that those commands wait for approval of the correction. Preserve its branch meanwhile.
After approval, record it and append the replacement ruling to every unstarted affected child's
notes before closing the decision. Then reopen only agreed work and goal, or create approved
correction children.
Unaffected work may proceed under jury's correction rule.
Mark the review card done with 'Overturned X; now Y; see <link>'; record approval and later
correction links in the bead and update the row. This settles the ruling, not the correction.
For older cards, review their prose explicitly; record chat rulings and clear the label through
local.md without creating a structured record.

## 7. Without local.md

With no local.md next to this file, there is no binding. Dispatch through your harness's
agent tool: a worker at the child's tier, a `review` reviewer at mid tier, a `math-review`
reviewer at top tier. With no other model family in reach, review in the same family and
record "reviewed in the same family" as an open item on the child. Where a step uses the
binding's record form, marker or label, write the same facts to the decision bead's notes.
