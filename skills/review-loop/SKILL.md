---
name: review-loop
description: Bound an audit-and-fix loop on a code change to a few rounds and end it, calling audit-changes for the finding half. Use when the user wants a branch, patch, or pull request reviewed and fixed, iterated until it is ready, or wants such a loop bounded, including "review this PR and fix what matters", "audit and fix this branch", and "once it lands, review it". Prefer audit-changes alone when the request is to audit, inspect, or report with no fixing.
---

# Review Loop

Audit one pinned change, fix only what is worth fixing, and stop. audit-changes finds; this skill decides which findings earn a fix, applies them, bounds the rounds, and hands back what was decided.

The boundary with audit-changes runs both ways. A request to audit, inspect, or report on a change, with nothing to be changed, is audit-changes on its own: run that skill and do not open a loop. A request to review and fix, to iterate on a change until it is ready, or to bound such a loop, is this skill, which calls audit-changes inside every round. A loop never substitutes its own reading of the diff for that audit.

Paths below are relative to the skills root, the directory that contains this skill's directory. The run script is `python3 review-protocol/scripts/review-run.py`, written as `review-run` from here on.

## Terms

- **Round**: one pass over the pinned change: finders, then validators, then triage, then one fix pass.
- **Finder** and **validator**: audit-changes' lanes. A validator is a fresh agent of a different model from the finder and answers confirm, reject, or needs-context for one candidate.
- **Scope**: what the pull request body says the change is for and, where a reader might expect more, what it leaves alone.
- **Triage**: a scope and proportionality judgement on each confirmed finding, made by one top-tier judge dispatched for it with the pull request body, separate from the finders and from whoever applies the fixes. It returns one verdict per finding: **FIX** in the smallest shape, **SIMPLIFY** to a named smaller version of a fix an earlier round already made, or **DECLINE** with a one-line reason the maintainer can paste into a review thread.
- **Accepted limit**: a declined finding.
- **Mutation gap**: a test-strength gap found by breaking a check on purpose, where the suite still passes although the property it names broke.

## 1. Open the run

Resolve the target and its base exactly as audit-changes step 1 does; that skill owns target resolution and the snapshot. Then run `review-run new loop`, which prints the run id and creates `docs/superpowers/review-runs/<id>`. That id is the loop's wave id for every pick, and its `ledger.tsv` is the loop's record. Each round's audit mints its own run directory; this one is the loop's and outlives them.

Round 1 needs the pull request body because the scope comes from it.
For an open pull request, use the live body.
If the pull request has yet to open, write the body to a scratch file in the worktree under the repository's pull request rules.
Every round's audit takes it as `--source pr-body=<file>` (audit-changes step 2), and the triage judge reads it beside the findings.

For user documentation, start from the base text.
Edit only sentences the change makes false and add only facts users need for the change.
Get the user's approval of the exact before and after text before review, including for later edits proposed during a round.
Reviewers flag errors in the approved text and leave additions, deletions, and rewrites for the user to approve.

## 2. Each round

1. Run a new audit-changes pass over the whole change. The base is fixed for the loop and the head moves with each fix pass, so a round snapshots the current head against that base and audits all of it, including code outside the last fixes, because cross-file interactions surface there. Narrowing a later round to the lines the last fix pass touched is not an option. Each audit run shares its frozen source copies and applicable rule files across lanes; a later round captures current source text again.
2. Keep earlier declines and rulings in the loop ledger for orchestrator triage. They do not enter later finder or validator prompts; fresh reviewers make independent judgments on the current snapshot.
3. Triage every confirmed finding, and the fixes earlier rounds already made along with them. Keep earlier fixes within this run; undo or simplify one only when the triage verdict cites a new, validated finding that earns a fix under section 3, Scope, then proportionality.
4. Give the fixer only the FIX and SIMPLIFY items, in the shape triage named, with the crash paragraph of `review-protocol/finder.md` copied into its brief. Record each DECLINE with `review-run log <run-dir> limit <finding> / <one-line reason>`.
5. Decide whether the loop stops.

## 3. Scope, then proportionality

Triage first asks whether a finding is in scope. It is when this change causes it and either fixing it serves what the scope says the change is for or the change broke something the body leaves alone; a finding about behaviour also needs a trigger a user can still reach at the current head. When a behaviour finding's evidence is a rebuilt file or a reading of the code rather than the trigger itself running, the loop's session runs the trigger once at the current head and gives the judge what it showed; when this machine cannot run it, the judge weighs the evidence there is. A finding outside the scope is DECLINE, reason "out of scope", however real: a fix that keeps alive what the change retires, or adds new work to what the body leaves alone, works against the change. A fix that restores what the change broke there is in scope.

An in-scope behaviour finding earns a fix when a realistic trigger in the documented workflow produces a wrong result that matters: a broken or unsafe artifact shipped, a record that lies, a check that passes what it exists to catch. The fix must also be small relative to that harm. An in-scope finding that the change lacks something the repository's rules require of it, such as a regression test, earns the smallest fix that supplies it. Weigh against it:

- triggers that need a hostile or unusual actor on the maintainer's own machine, or inputs the pipeline never produces; these are declined;
- lines of code and test fixture added, new branches, engine- or platform-specific paths;
- prose added to READMEs and commit messages.

A behaviour concern without a reproducible failure or a measurement that supports it is report-only.
Record it as a DECLINE, with at most a limitation line or a question for the user.
If a fixer receives such an item as FIX or SIMPLIFY, return the concern and leave the behaviour as it stands.

Preference order: decline with a reason; a one-line comment or README sentence stating the limit; the smallest code change; anything bigger only when the harm is real and likely.

The bar does not apply to a confirmed breach of a repository instruction: it is FIX in its smallest shape unless the maintainer has granted an exception, whatever its severity.

## 4. Severity

Severity is audit-changes' one scale: high for security, data loss or corruption, or a wrong result; medium for incorrect behaviour on a reachable input the change did not intend, with bounded impact; low for correct but misleading or fragile. An instruction finding takes the severity of the consequence its rule states, and medium when the rule states none. Do not introduce a second scale. Give the triage judge this whole section and section 3.

A mutation gap is medium only when the pull request body or the test itself claims the property that broke. Otherwise it is low.

## 5. When the loop stops

**Normal stop.** The loop ends after the first round in which no confirmed finding of medium severity or above survives triage as FIX. Decide that with the script rather than by hand. After triage, write the round's post-triage view to `<run-dir>/validations.json` as a list of objects with the keys `candidate`, `lane`, `disposition` and `severity`, recording a FIX as `confirm` at the finding's severity and a DECLINE or a SIMPLIFY as `reject`, then run `review-run should-stop <run-dir> --min-severity medium`. The validators' own file stays in the audit's run directory and is not edited.

Read that command's exit status, not the word it prints: `should-stop` is named for audit-changes' fast-fail, where a confirmed finding stops the fan-out, so its words read backwards here. Exit 1, printed as `continue`, means nothing medium or above survived, so this round's fix pass is the last one and the loop ends. Exit 0, printed as `stop`, means one did, so run another round. Exit 2 means a bad or missing file: stop and report it. An exit 1 round whose audit reports a compliance check that did not run (audit-changes step 6) still ends the loop, but without a clean audit, which is not a normal stop.

**Cap.** At most 3 rounds. When round 3 still leaves a medium-or-higher FIX open, convene the jury once, apply one fix pass directed by its answers with focused verification, and end the loop. Never run a fourth round, and never present a capped loop as a converged one: say that it hit the cap and what remains open.

**Blocker.** When a correctness or security blocker remains after that pass, pause the lane and hand it to the maintainer rather than fixing on.

## 6. The jury at the cap

Convene the jury once, through the `jury` skill, including its tie-break dispatch when requested by the verdict, with the pull request body for the scope. Its question file asks exactly:

1. For each open confirmed finding: FIX at the smallest adequate scope, or DECLINE as an accepted limit?
2. Does any earlier DECLINE or SIMPLIFY now look unsafe, given the accumulated changes?
3. After those fixes, is the pull request ready?

The capped final fix pass is a standing grant to apply the jury's result without a new delegation request.
Follow `jury` for authority, recording, closure, page feedback and correction approval; keep this loop's cap and final verification.
Convene it at the cap and nowhere else.

## 7. End of the lane

Hand the maintainer one list: every remaining low finding, and every DECLINE with its one-line reason. That list is where a misjudged severity gets caught, so it is complete: no entry is summarized away and no count stands in for the entries. Report alongside it how many rounds ran, whether the loop stopped normally, at the cap, or without a clean audit, what the fix passes changed measured against the scope, the run directory and its `ledger.tsv`, and every coverage gap the rounds' audits recorded. The report ends with the change: work outside the scope stays on the list as a declined finding, and the maintainer decides whether it becomes another change.

## Failure handling

After the dispatching-agents retry step, a failed dispatch and a picker exit 3 are the same thing: a coverage gap. Log it with `review-run log <run-dir> gap <lane>: <command and its output>`, continue with the remaining lanes, and never retry, reroute, or substitute a different venue, account, vendor or model. A round whose finder lanes all failed is not a round that found nothing: report it, and do not count it toward the cap or read it as a normal stop.
