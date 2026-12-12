---
name: writing-for-humans
description: Use when drafting or revising something the user will send, post, file, or keep: a PR body, a review, an issue, a status update, a summary, an email, a message to a colleague. Ordinary replies in this conversation keep their usual style.
---

# Writing for humans

This shapes text another person will read on their own, without you there to explain it. That reader is busy, does not know what you were doing, and reads the first line and maybe the last. Work out what they need to understand, decide, or do, and write for that.

Short is not the goal. Cut the story of how you got here; keep every fact the reader needs to act, including the fix, the condition it depends on, and any real uncertainty. Under a length limit, cut background and the example before the one clause that says why the fix or the method works. Use only facts you were given or verified. Treat a suggested cause as a lead to check, and verify it before stating it as the cause. When you shorten or reword a claim, keep it exactly as strong as its source: every condition and its scope, "a" or "the", "should fix" or "fixes". Add "only", "precisely" or "therefore" only where the source supports them. A path, a line number, an error string, or a test result you did not see is a guess: label it as one or leave it out.

## For a pull request

Before filling the template, write the problem in two sentences: first, what fails and what it costs the reader; second, a verified number or symptom that shows the cost.
Build the body from these sentences, following the repository's rules for its remaining content.
A concrete observation is a number or symptom the reader cares about, rather than the command, process id, or path used to measure it.
Use the facts you have; a missing measurement is no reason to invent one.

Default to one to three source lines per template section, with one sentence per line.
A longer section earns its lines only with facts the reader would otherwise miss when deciding what to do.
Cut details already visible in the diff or checks.

Read `local.md` when present for the intended reader, vocabulary, and a model opening.
For the final checker pass, supply `--word-list PATH` for a local or repository Markdown bullet list of words or phrases to review.
Supply `--pr-template PATH` when checking a PR body against its template.
These add `jargon` and `pr-length` findings for review; the existing exit codes and disposition requirement still apply.
The length warning compares nonblank source lines and fires above twice the larger of the template's length and three lines per section.

## Before the first Markdown edit

For an existing file, capture its exact pre-edit bytes in excluded worktree scratch, including changes already present at task start.
Pass that snapshot explicitly to the check below with `--baseline SNAPSHOT`.
Use a revision only after verifying byte equality with the pre-edit file; never silently substitute HEAD.
A missing baseline makes edited-file validation incomplete.
New Markdown files and message drafts are checked in full; write a message draft to a file in excluded scratch first.

## 1. The point goes in the first line

Start with the conclusion: what changed, what is broken, or what you want. Write it as a full sentence. If you can set the title, the point goes there and the first line of the body gives the strongest fact behind it; with a fixed or generic title, the point goes in the opening sentence.

Thank or welcome the reader in only two kinds of text.
A CONTRIBUTING guide or a README's contributing section, written for outside contributors, gets a welcoming opening even when the body is strict.
Acknowledge the contributor's effort first, keep strictness in the rule sections, and avoid bossy openers ("Read this before opening a PR", "You must ...").
A reply to a really careful review of your pull request opens by thanking the reviewer; a reply to any other review opens with its answer.
Everything else opens on its point and ends on its ask or last fact, with no line thanking, welcoming, or praising the reader.
That includes reviews, PR bodies, commit messages, runbooks, and READMEs: such a line is filler there, and in the user's name it reads as absurd.
A runbook, a procedure, or a README opens with what it is for.

| kind | setup | point |
|---|---|---|
| PR body | "This PR addresses an issue in the config parser." | "A blank line in config.ini made the parser drop every key after it." |
| Issue | "I've been seeing some strange behaviour lately." | "chezmoi apply exits 1 on any machine with Safari open." |
| Status update | "Quick update on where things are." | "The import is blocked on the TZ bug; the fix is in review as #212." |

## 2. One purpose per text

Organise the text around what was asked. In a pull request or issue thread, read the whole thread first, then write the least that moves its subject forward. If the request had three questions, answer all three here. A separate problem you notice while writing, one that needs its own owner or resolution, becomes its own message or issue. Link to it from this one. Draft it; do not file it unless asked. Something you noticed but are not addressing here still gets one line saying so, so the reader knows you saw it. Something that blocks the main point stays in, because it is part of the answer.

## 3. Specific over general

Use the most specific verified details the reader needs: names, dates, quantities, versions, or exact error text.
Include a command when the reader needs to run or inspect it.
When you do not know something, say what you checked and what you did not.

Weak: "Fails sometimes under load."
Better: "Fails about 1 run in 5 at worker.py:212 with RuntimeError: dictionary changed size during iteration. Reproduced with pytest -n 8 tests/test_pool.py."

Name things as the reader does, including when an established codebase term differs from the reader's words.
Describe the thing in familiar words; keep an exact code name when the reader needs it to find or use the thing.
A name you coined while working (an option letter, a phase name, a nickname for a bug) becomes a description of the thing.
Introduce a new name or abbreviation only when the text refers to it repeatedly, and define it where it first appears.

Weak: "With the T2 bound the sweep finishes."
Better: "With the sharper conductor bound, the search over all genus 2 curves finishes in a day."

## 4. For a failure: the cost first, then what you know

One sentence on what broke and what it costs the reader. Then only the parts you have: the cause, the fix, the evidence that the fix works. Parts you do not have stay missing; say so.

Cause known: "The migration drops users.last_seen before the backfill reads it, so every row lands NULL. Fix: move the backfill ahead of the DROP (migrations/0042.sql:18). Verified on a restored snapshot: 12,904 rows populated, 0 NULL."

Cause unknown: what breaks, the smallest way to reproduce it, and what you ruled out. Name the boundary you found ("works at p = 2^31 - 1, crashes at p = 2^61 - 1"). No guess at the mechanism.

## 5. Number steps only when order matters

Steps to reproduce, migrate, or deploy: numbered, one action each. Use bullets for unordered items, unless numbers are needed so people can refer to items by number.

## 6. When someone else wrote the work, open with what is right and what is wrong together

This rule applies only when a person other than you wrote the thing you are commenting on.
The first line names a strength the work shows and the main problem, in one sentence or two adjacent ones.
Neither part is required: with no real strength, open with the problem; with no problem, say so.
Do not invent either.

Better: "The retry loop is the right fix. One thing: this drops the error when n == 0."

## 7. End on the one action you want, if there is one

If the reader must do something, the last line names that one thing: approve, confirm the reproduction, answer a named question. The ask goes last, not first. If nothing is needed, stop when the answer is complete; do not add "let me know what you think".

## Before sending

Run the checker after the final Markdown edit and before handback, and before sending a message in the user's name.
Hand it to a worker on a cheap model, told to use the writing-for-humans-check skill and return only that skill's report.
Pass the file's absolute path, then `--baseline SNAPSHOT` for an edited existing file, then `report-only` when the words are the user's own.
That skill runs `scripts/check.py` from this directory and fixes padding, vagueness, and layout findings in place.
It returns the checker's final line, `clean`, `findings`, or `incomplete`, with a reason for each finding it kept.

If `dispatching-agents/local.md` exists, pick the worker with `fleet-pick --lane wfh.check --json` and launch the returned wrapper, model, and args through `fleet-run` as that file shows.
When this session bypasses permissions, add the worker harness's bypass flag, `--dangerously-skip-permissions` for Claude Code or `--dangerously-bypass-approvals-and-sandbox` for Codex.
When this session prompts for permissions, pick with `fleet-pick --lane wfh.check --native <your wrapper> --json` instead and spawn the returned model with your harness's agent tool.
On a failed dispatch, rerun the same pick once with `--retry <file holding its output>`.
Without that binding, spawn the worker with your harness's agent tool on its cheapest model.
When the picker exits nonzero, the retry fails too, or the harness cannot spawn a worker, follow the check skill's steps yourself.

Each finding needs a correction or a specific recorded review disposition before validation is complete.
Decide the findings it leaves for you, and every finding in `report-only` mode, under Scope below.
`incomplete` means the check did not run; fix the cause and run it again.
Read the file after the check returns, since it may have reworded sentences.
Separately review content: confirm that the requested sentences exist, the requested edit occurred, and the response is not a refusal.
The report is for you; keep it out of your reply.

## Scope

These rules shape the artifact you will post. The chat reply that hands it over keeps its usual style; if the person reading your reply is the one deciding, the reply is the artifact.

When the words are the user's own, a draft they wrote or something they said in chat, keep their voice: their line breaks, person, connectives, and punctuation. Change a sentence of theirs only when it is wrong or a reader would misread it, even when the checker flags it.

Repository instructions (AGENTS.md, CLAUDE.md) decide structure and formatting: length limits, one bullet per file, ASCII only, no trailers. They win over anything here. This skill sets no limit on list length.

For the layout of a full pull request review or an issue triage reply, read reviewing.md next to this file. When another skill produced the findings (for example audit-changes), that skill owns what is true; this one only orders and words it.

For mathematical text (a proof, a paper or its abstract, or a message, pull request or docstring that explains an argument or a computation), read mathematics.md next to this file.
