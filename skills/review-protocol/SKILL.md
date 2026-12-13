---
name: review-protocol
description: Shared lane brief and run script for audit-changes and harden-plan. Not invoked directly.
disable-model-invocation: true
disable-slash-command: true
---

# Review Protocol

Finders get `finder.md` and validators get `validator.md`, assembled by `python3 <this directory>/scripts/review-run.py brief <run-dir> --lane <name> --type finder|validator --skill <skill>`.
The shared brief comes first, followed by the skill addendum, any lens, and the snapshot or document copy.
Document reviews still include `goals.md` after the shared brief.
Audit goals come from the supplied PR body, which the brief includes as source evidence.
Audit callers use repeated `--source <kind>=<file>`, repeated `--rules <file>`, and validator-only `--candidate <file>`.
Source kinds are `pr-title`, `pr-body`, `pr-thread`, and `issue`.
The first audit brief copies source bytes unchanged under `<run-dir>/sources/` and records their original paths, kinds, hashes, and stored paths in `<run-dir>/sources.json`.
Repeat the original `--source` arguments for each lane so the script can match the kinds and paths to its frozen copies.
Record URL or issue linkage and capture time separately with `review-run log`.
A validator receives one verbatim candidate from the original finder output, which the caller retains separately.

The snapshot saves the exact patch and fingerprint and a companion `moves.diff` for the same comparison, including dirty worktree files when requested.
The diff-first finder and validators receive the moved-line diff when available, with moved removals in magenta and moved additions in cyan.
When it is unavailable, their prompts name the gap and direct the reviewer to compare with the base before classifying new lines.
Each lane receipt at `lanes/<lane>.receipt.json` records input hashes and copied paths, including its snapshot evidence, and the final prompt hash.

For audit prompts, `--context` and `--doc` are rejected. Finders reject `--candidate`; validators require it. `verify-brief <run-dir> --lane <name>` checks copied inputs and the prompt against the lane receipt. Exit 1 from `verify-brief` or `dispatch` means integrity verification failed: discard the lane result and log a coverage gap. Exit 2 from `brief` means an input is missing or invalid. `dispatch <run-dir> --lane <name>` verifies the prompt and prints a fixed, short instruction to read and follow the complete prompt at its absolute path. That generated instruction is the entire worker task. Dispatch it unchanged; prompt contents and extra context do not belong in argv or a wrapper. Each finder and validator starts in a fresh context with no inherited conversation and may inspect repository evidence required by its lens. Verify after the worker returns and before counting its result. Local hashes prove recorded bytes and assembly integrity; they do not prove remote authenticity or describe other harness context.

CLI callers save the picker's JSON, then run `run-lane <run-dir> --lane <name> --pick <pick-file>`.
The runner parses the pick's arguments, uses the selected wrapper's command shape, closes stdin, and stops the worker after 90 minutes by default.
Use `--timeout <seconds>` to set a different deadline.
Add `--yolo` only when the parent session bypasses permissions.
Audit lanes use their verified prompt and receipt.
Document reviewers and judges pass `--task-file <file>` for a completed task file.
The runner freezes that file and checks its hash after the worker returns.

A lane counts only when `run-lane` exits 0: the worker exited 0, its result is non-empty, and its prompt still matches. Results are `lanes/<name>.result.md`, diagnostics are `lanes/<name>.stderr` (including stdout on failure), and `lanes/<name>.exit` records the completion status. Codex stdout is retained separately as `lanes/<name>.stdout`. Exit 1 means an incomplete lane or an integrity failure; apply the calling skill's failure policy. Exit 2 means bad input. A non-empty reply can still be bookkeeping; the caller checks its content before counting it as a review. Native callers continue to use `dispatch` and the harness lifecycle.

When `fleet-pick --retry` exits 4 because OpenAI's cyber filter refused an audit lane, record that cause in the lane's coverage gap with `review-run log <run-dir> gap <text>`.

`--context` and `--doc` remain available to callers such as harden-plan. Audit callers use the declared source, rule, and candidate inputs instead.

A skill that uses this protocol keeps its own `finder-addendum.md` beside its `SKILL.md`, a `validator-addendum.md` when it runs validator lanes, and one file per lens under `lenses/`. The addendum carries the skill's target-specific rejects and candidate fields; the brief carries what every lane shares.

The script's other subcommands are `new`, `snapshot`, `recheck`, `copy`, `write`, `log`, `verify-brief`, `dispatch`, `run-lane` and `should-stop`; each skill names the ones it uses. `copy` and `write` exit 3 without overwriting the document when its current hash differs from the last recorded hash. Exit 2 from any subcommand means a missing file or bad input, named on stderr: the calling skill stops and reports it rather than assembling a prompt by hand.
