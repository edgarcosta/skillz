---
name: handback-tracker
description: Use when a handback goes on a tracker (page or Markdown form) under the Handbacks rules in your global instructions; to resume a tracker recorded on a bead; or at the start of each user turn in a conversation that owns a tracker.
---

# Handback tracker

## Roles and reply order

These roles apply when the user names an orchestrator or a dispatch brief explicitly assigns a coordinator or a remote contact.
Without such a named role, start no coordinator: wherever a step below names the coordinator, the tracker owner does that step itself, reading tracker state and responses directly and dispatching the pre-handback pass to a mechanical-lane worker.
The tracker owner is the session responsible for the user conversation, publication, and decisions within its granted authority.
Before any tool call on a new message, including bead, tracker, or transcript recovery reads after compaction or resumption, reply from remembered facts and state uncertainty.
A coordinator is a subagent explicitly briefed for one bounded batch that dispatches workers, collects their reports, and reports to the tracker owner.
After replying, the owner routes checks, rendering, state updates, and response reads through that coordinator and reads only its report.
Use the existing session batch for a lone check; start a coordinator for a short readback batch if none exists.
The owner never reads tracker state, responses, or worker summaries directly.
A coordinator stays running until its own workers finish or are confirmed stopped.
Workers do their assigned work and return without delegating; an ordinary headless brief remains a worker assignment when it reads this skill.
Only the owner launches its coordinator; recovery of a lost coordinator follows bead-orchestration's bounded recovery procedure before replacement assignments.
A named remote contact's brief names the originating orchestrator as its reply and report recipient and limits its scope and authority to explicit grants.
Reading this skill grants no user-facing or publication authority.

A handback is something the user must do because the session cannot: a command on their machine,
an action behind their credentials, or a decision. This skill covers both tracker forms: a
page and a Markdown file.

Keep one page per conversation: handbacks, jury cards and plan summaries share its source state.
Under "Needs you", sort groups and ungrouped steps by level, then waiting decisions, then step number.
Keep each group together at its highest open member's level; sort its members by the same keys.
Keep completed steps below.
For document feedback, put each contested point on that page as a decision card, through `jury` when delegated.
The session revises the working document; never ask the user to edit or comment on the document.
A deliverable requested as a page is linked from the session's page; working files remain linked evidence.
When the conversation owns a page, put every handback on it, including single-PR push and merge commands.
Chat carries the page link and the one next action.

A request to review earlier rulings starts a fresh collection through `jury` and its own `Decision review:` pointer.
Inside a conversation that already owns a page, this review is the one second page; keep the task's `Handback:` pointer.
Each page retains its own source state and responses, and resumes from its own pointer.

## Before any handback

Before preparing approval or merge steps, identify the pull request this session owns or that the user explicitly assigns here.
A request naming no pull request targets this session's single reviewed pull request awaiting CI; if there is more than one or none, ask which one.
A number in pasted text is context; a pull request another session owns or reviews gets no step here unless the user explicitly reassigns it.

Have the coordinator dispatch a mechanical-lane worker to check the draft before handing over commands or decisions,
in chat or either tracker form. The worker runs this pass and reports to the coordinator; the tracker owner reads the coordinator report.
After your reply to the user, assign response reads through the coordinator to a worker; see [Publish and read back](#publish-and-read-back), step 4.

1. Run `python3 -B scripts/handback-state` for every branch, PR, and issue the handback touches.
   Use `--checkout` when a step depends on a checkout's freshness. Check other live state
   through its available tool or script.
2. Drop steps already done. For state the worker cannot see, say "I can't see X from here"
   and make the command check before it acts. An unseen queue delivery, for example,
   needs a delivery command that reports "already filed" when satisfied.
3. Run `python3 -B scripts/check-commands.py DRAFT.md` on every command block in the draft,
   including page commands. Put the blocks in fenced shell blocks for the checker.
   Correct every reported problem before returning the draft.
   For an inline handback with a relative posting file, show its resolved absolute path outside the command block.
4. Report what is done, what is still needed, and what could not be seen, with the checked
   commands. Hand over only what that report says is still needed, with one line naming
   what is already done. If no user action remains, give the result alone.

Before each pointer to a push or PR step, including an earlier page, run `python3 -B scripts/handback-page.py pointer STATE.json STEP_ID`; on exit 2, warn the user and refresh that step ahead of queued page updates.

The scripts live beside this skill. Run `python3 -B scripts/handback-state --help` for selectors:
`--branch REMOTE BRANCH`, `--pr REPO NUMBER`, `--pr-branch REPO OWNER:BRANCH`,
`--issue REPO NUMBER`, `--issue-title REPO TITLE`, and `--checkout PATH REMOTE`.
Repeat selectors for multiple items; `-C PATH` selects the local checkout for branch checks.
Its exit 0 means all items were checked, including absent items and failed CI;
1 means at least one item could not be checked; 2 means invalid arguments.
On 1, retain the unseen-state explanation and a command that checks before acting.
The command checker exits 0 when all blocks pass, 1 for findings, and 2 for input errors.

## State and commands

Keep the source JSON and generated files in the worktree's scratch directory, such as
`docs/superpowers/handback/`. In commands below, replace `STATE.json`, `PAGE.html`, `PAGE.md`
and `DBDIR` with absolute paths there. The script lives beside this skill under `scripts/`;
the commands write this skill's directory as `<this directory>`.

Use the writing-for-humans skill for all authored prose in either tracker form, including jury cards;
keep quoted juror lines and source text verbatim.
For each open decision, read `../i-have-adhd/SKILL.md` when present and apply its output rules
to the title, context, recommendation, and option labels only. When absent, lead with the choice, make the next action
obvious, and remove tangents. Context states the concrete event that went wrong, the choice,
and what happens if the user does nothing. Render enforces the short form: title at most 15 words;
context prose outside tables at most 3 sentences and 60 words; recommendation at most 2 sentences; option labels at most
12 words. Keep the exact jury question in `question`, shown as closed evidence in HTML.
For each command, Where names the machine and shell. Why explains the command's effect and whether it changes anything,
and describes its targets in words. Link existing remote targets, give absolute paths for local work and drafts,
and identify objects the command will create. Success says what proves
it worked and who checks. Follow the Handbacks rules in your global instructions for runnable
commands and readable `tee` logs. Keep secret values off the hosted page.

Compare each set's membership and plain-language descriptions with the actual source; use a shared choice when it applies to all items, or grouped individual cards when choices may differ.

The JSON fields are:

- `title` (two to four words), `goal`, `now` (whose move and one next action), `updated`;
  `steps`, `after`, `sessions`, `done`, `side_notes` (lists); `url` once published.
- Optional `repo` (`owner/name`) makes bare `#N` references link to that repository's issues and pull requests.
  Without `repo`, `render` exits 2 and names a field containing a bare `#N` that would be linked.
  Command text, questions, juror replies, preview bodies, and appendix text are exempt.
  Write references to other repositories as `owner/name#N`; short forms such as `name#N` stay plain.
  Refer to steps as "step 3". URLs, `[label](url)`, and `owner/name#N` link outside inline code; URL-only code spans also link.
- Each step: stable `id` and positive integer `num`, `kind` (`command` or `decision`),
  `status` (`open` or `done`), `title`. Open steps require `priority`: `high`, `medium`, or `low`;
  high steps require a one-line `priority_reason`. Judge importance by deadlines, consequences of delay, and dependencies.
  Older integers read as 1=high, 2-3=medium, and 4+=low; save levels at the next update.
  Supply missing levels and high reasons before republishing; numbers stay fixed.
- Open command: `where`, `why`, `success`, `command`; optional `time` when over a minute.
  Finished command: `result`.
- A command that posts text (a PR body, comment, review, issue, or message) carries `previews`, a list of
  `{"title", "path"}` with absolute paths; the page renders each file above the command.
  The command posts straight from that file, so the preview is where the user reads the text.
- Optional command `live` uses the selectors documented in `handback-page.py --help`.
  For several branches, `live.branches` lists branch selector objects; each inherits shared fields from `live`.
  Include every stack branch for `gh stack push --remote X`.
  For body-only edits without a branch, set `live.repo` and lists of PR numbers in `live.prs` or issue numbers in `live.issues`.
  Each body edit or comment uses `-R` or `--repo` and `-F` or `--body-file`.
- Open decision: `recommendation`, with the alternative in one sentence;
  the renderer uses its prefix (`Panel majority:`, `Mine (no vote):`, or neither) to label the recommended option.
  It shows text beyond the option letter once below the options.
  `options` as objects with `id` and plain `label`; `replies` maps note ids to your answers.
  Optional `context` explains the choice without chat context; pipe tables render in both forms.
  Optional `notes` maps the same ids to the user's note text for quotations in both formats.
  Optional `question` keeps the exact source text on the card, after Context and before Options.
  Optional `ruling` records the decision taken; `built` is a list describing what used it, with complete URLs.
  Both appear before the response controls. A provisional ruling leaves the user's choice unselected.
  Finished decision: `answer`. A settled jury card keeps its full evidence, ruling, built work,
  quoted notes and replies in a closed read-only disclosure. Later feedback goes through chat.
  Jury decisions keep nonempty `options` at every status; `recommendation` is optional when settled.
  Queue later decisions in `after` with owner `You`.
- An open decision needs validated `jury` evidence or `direct`: an object with `reason`
  (`access` for access only the user holds, `intent` for their own intent, or `action` for an action
  in their name) and nonempty `text` explaining that reason. Render exits 2 if neither is present
  or a supplied `direct` is invalid, and prints the declared reason and explanation on the card.
  This checks the declaration, not its truth or the jury's authority.
  Migration: before rendering an older state, convert each open unjuried decision through `jury`
  or add a truthful `direct` reason. Closed decisions and commands keep their existing validation.
- Optional decision `waiting`, a boolean: `true` marks a decision that holds work until the user rules.
  Set it on a card whose `decision-review verdict` action is `wait`; `decision-review collect` sets it itself.
  The verdict alone decides the marker; a review label is not a wait verdict.
  Render shows each open waiting card as "Waiting for your ruling", an open jury card with an applied ruling as
  "Optional review", and prefixes `now` with the open waiting count.
- Optional decision `jury`: nonempty `lines` of juror objects and optional `agreement`,
  one authored line with its count. Each juror has nonempty `juror` and `model` display strings;
  juror names are unique within a decision. Optional `pick` and `reason` keep complete PICK and
  REASON source lines.
  Optional `label` is the source label. A string requires matching labelled prefixes;
  null permits bare prefixes for one conversion target. Each run requires distinct source labels.
  An absent `label` uses the decision's id; render also accepts bare prefixes
  on such a decision, as older states have them.
  Converter diagnostics use optional `status`; render rejects roster-only lines.
  The converter derives backing from complete evidence pairs and the decision's current options.
  The renderer adds visually distinct endorsements, conditional marks, and recommendation labels beside options.
  Options added from proposals carry `proposed: true`; proposer names are derived too.
  Conversion writes derived `support` entries with `juror`, resolved `option` or null,
  `conditional` and `outcome`, using the same interpretation as rendering.
- Optional `appendix`: objects with nonempty `title` and source `text`, shown after Side notes.
  HTML keeps each source in a closed disclosure; Markdown uses text fences.
- Optional `groups`: objects with nonempty `title` and nonempty `steps` lists of step ids.
  Each group's open members render together, and members occur in only one group.
  Grouping explicitly promotes lower-level members; ungrouped runs use Other steps headings.
- `after`: objects with `num`, `owner` (`You`, `Me`, `You, maybe`), `title`, and optional
  `id` to preserve the number on promotion to a step. Commands wait until their inputs exist.
- `sessions`: objects with `session`, `owns`, `state`; shown when there is more than one.
  `done` and `side_notes`: text lists.

Keep one decision step per source label.

Run these for the command contract and argument help:

```bash
python3 -B <this directory>/scripts/handback-page.py --help
python3 -B <this directory>/scripts/handback-page.py render --help
python3 -B <this directory>/scripts/handback-page.py pointer --help
python3 -B <this directory>/scripts/handback-page.py published --help
python3 -B <this directory>/scripts/handback-page.py read --help
python3 -B <this directory>/scripts/handback-page.py jury --help
```

Each command exits **0** on success, including help. Exit **2** means invalid arguments,
invalid state, or input/output failure. On 2, correct the reported problem before publishing.

### Convert jury replies

Before dispatching the jury, give each labelled question a source label such as F5.
Ask jurors to open with every PICK and REASON pair, labelled unless the question is bare, before any argument.
Set `jury.label` when the page id differs from the source label, or to null for a bare single question;
separate runs may reuse a source label with distinct page ids.
Add jury decisions to the state only when every reply or failure file is ready, then convert at once.
Author each decision's title, context, recommendation, options, and stable number from the question file.
Each jury decision to convert (a target) needs at least one authored option.
For a label answered only by `none` or `new:`, author an option with id `none`.
Each target's `jury.lines` supplies the same juror/model roster, with no `pick`, `reason` or `status` yet.
Check the authored fields against the exact question sent to the panel before conversion.

```bash
python3 -B <this directory>/scripts/handback-page.py jury CARD.json \
  --question QUESTION.txt --sentinel END-OF-JURY-REPLY \
  --reply amber=/absolute/path/reply-a.txt --reply blue=/absolute/path/reply-b.txt -o STATE.json
```

Supply every roster juror exactly once through `--reply juror=/absolute/path/reply.txt` or `--failed juror=/absolute/path/failure.txt`.
A failure file starts with `no reply, exit <integer>`, followed by the command and last error line.
The converter copies it as a diagnostic; it runs no command.
Reply filenames carry no meaning.
Labels in `PICK F5:` and `REASON F5:` name source labels.
Only the opening block of PICK, REASON, and blank lines supplies evidence; argument text stays quoted.
Labels and prefixes are case-sensitive.
The last nonblank reply line must match the chosen sentinel.
Missing lines, truncation, and unmatched picks remain visible, with no inferred vote.
An authored option id followed by an end of line, `.`, `,`, `;`, `:`, or a space counts as a vote.
Text after the separator makes the vote conditional.
Complete `new:` proposals reuse an identical option label or receive the first unused letter from A to Z.

Conversion preserves other steps and existing appendix sources, puts the exact question on every target card, and appends the full replies to the appendix.
Source-labelled appendix titles name the decisions and their source labels.
Exit 0 means the draft was written, including incomplete replies; exit 2 leaves an existing output unchanged.
A redo starts from the roster-only scaffold; an already converted state has no targets.
To add a run, copy the tracker state to a new `CARD.json`, add the roster-only decisions there, and pass the tracker state path to `-o`; a redo reuses that `CARD.json`.
Add each run when it is ruled.
Copy the decision objects from the jury record's scaffold, which jury's binding locates, into `CARD.json`.
Set ids to `BEAD~LABEL`, `jury.label` to the source label, and a `priority` level on each open card.
Assign the next unused numbers, respecting the sidecar's reservations, and copy `ruling` from the record's `Provisional X (at): text` line.
Mirror later ruling and built edits to the same cards.
Held cards keep their `RUN~LABEL` ids after approval.
Keep the recorded bead id at the end of the ruling line on every later mirror; use that bead for the current-record check.
Conversion leaves page responses and number reservations to the usual read and render commands.

Conversion keeps full proposed labels in the editable state. Before rendering, shorten any overlong
option label and keep `jury.support` unchanged; its option ids preserve the votes beside the short labels.
After conversion, read the replies, then write each decision's `agreement` and revise its
`recommendation` in the output state before rendering. Omit agreement unless every replying juror makes that point.
When the diagnostic names a reply, leave the reply unchanged and show the user the diagnostic with that reply.

## Publish and read back

The session owning the tracker publishes it and assigns rendering and response reads through the coordinator after its reply to the user, including on resumption.
This applies to both forms; reading `tee` logs may go to a worker.
After the reply, each new chat message triggers one assigned readback, even when it concerns something else; do not poll.

1. When the repo has `.beads/`, read the bead with `bd show BEAD`.
   Reuse its recorded tracker and state file. With the Artifact tool, read an existing
   tracker with action `read` before republishing.
   If the state or numbers file is lost, rebuild it from the artifact read, keeping the
   page's `data-step` ids and `data-num` numbers. The numbers file maps number strings to
   ids, or `null` for after items without an id.
   For a Markdown tracker, recover from its `.md` file and the state path recorded on the
   bead. A rebuilt numbers file cannot restore reservations for removed steps.
2. Read the responses as described below, then write `STATE.json` using the fields above.
   Run `read` immediately before `render`, every time, and edit only the source JSON:

   ```bash
   python3 -B <this directory>/scripts/handback-page.py read STATE.json DBDIR
   python3 -B <this directory>/scripts/handback-page.py render STATE.json -o PAGE.html
   ```

   For the first publish, create an empty `DBDIR`.
   `read` saves each collection's UTC read time and responses in `<state stem>.readback.json` beside the state.
   For a published state with `url`, render's exit 2 lists missing or stale readback and responses to apply.
   Apply the listed responses, or read again when requested, then rerun `read` and `render`.
   For a pick needing clarification, set the card's `seen_pick` to `{"option":"CHOICE","at":"PICK_TIMESTAMP"}` from the readback.
   This acknowledges that exact pick while keeping the card open for clarification.
   Render checks and saves `<state stem>.numbers.json` beside the state file automatically.
   Keep this sidecar with the state across sessions; it reserves numbers even for removed steps.
3. Publish `PAGE.html` with the Artifact tool, explicitly declaring `capabilities: {db:{}}`.
   Keep the page private. On every republish, pass the `url` saved in state; omit `url` only
   on the first publish. If publishing is refused because the page changed, re-read the
   tracker, source state and responses. Render again and republish with the saved `url`;
   never merge the HTML.
   After the first publish, save its URL in state and record the URL and absolute state path
   on the bead as `Handback: URL; state: ABSOLUTE_PATH`.
   Use `bd update BEAD --notes "CURRENT_STATE"` to replace notes with current state,
   retaining all active task and review pointers. Retain a rejected notes update in excluded scratch.
   For a review page, use `Decision review:` and preserve the task's `Handback:` pointer.
   With no goal, give `Handback: URL; state: ABSOLUTE_PATH` for a task or
   `Decision review: URL; state: ABSOLUTE_PATH` for a review in chat.
   Hand the user the page link and the one next action.
4. After your reply to the user, have the coordinator assign the three response lists below to a worker before other work.
   Read the coordinator report and act on new picks, ticks, and notes first.
   Read once per user turn and immediately before each render; **never watch or poll the page.**
   Use ArtifactData action `list` (older harnesses: Artifact action `read_db` with `db_op: "list"`).
   Use a fresh `DBDIR` for each readback.
   Make these three calls, replacing `URL` with the saved artifact URL and `DBDIR` with the absolute directory path:

   ```json
   {"action":"list","url":"URL","collection":"ticks","out_dir":"DBDIR","query":{"limit":1000}}
   {"action":"list","url":"URL","collection":"picks","out_dir":"DBDIR","query":{"limit":1000}}
   {"action":"list","url":"URL","collection":"notes","out_dir":"DBDIR","query":{"limit":1000}}
   ```

   When a collection returns `next_cursor`, repeat its call with that cursor until no `next_cursor` remains.
   The files are `DBDIR/<collection>/<doc-id>.json`, each holding the document body.
   After an empty list result, create that collection's empty directory in `DBDIR`.
   A missing directory leaves that collection's saved responses and read time unchanged.
   Then run:

   ```bash
   python3 -B <this directory>/scripts/handback-page.py read STATE.json DBDIR
   ```

   With the artifact database query tool, save its JSON lines (`id`, `data`, and `updatedAt`) in one file per collection.
   Query each collection for `at` newer than its own timestamp in the saved `read_at` map minus 10 minutes, such as `read_at.picks` minus 10 minutes.
   This overlap covers the gap between querying and saving the read time, and browser clock lag within that window.
   Without a timestamp for that collection, query all its responses.
   Name the files `ticks.jsonl`, `picks.jsonl`, and `notes.jsonl`, then pass all three to `read`:

   ```bash
   python3 -B <this directory>/scripts/handback-page.py read STATE.json ticks.jsonl picks.jsonl notes.jsonl
   ```

   For a differently named file, run `read STATE.json QUERY.jsonl --collection picks` (or `ticks` or `notes`).
   JSON-lines reads merge responses into the saved record, retaining earlier responses omitted by incremental queries.
   Use `read --replace` only with unfiltered query results; it replaces each supplied collection, including deletions.
   A `DBDIR` read replaces each collection whose directory is present, including deletions.
   Render requires all three collections read within 15 minutes; reading one leaves the other read times unchanged.
   Keep the readback sidecar with the state across sessions.

   Act on this report of current ticks, decision picks, and unanswered notes.
   A tick confirms the current command was run.
   Judge success from its `tee` log, or the live remote state for push or PR steps, before marking it done.
   Read both before asking the user anything; they never need to paste output.
   Command failures and surprises belong in chat.
   To ask for a re-run of an unchanged command, delete its `ticks` document with ArtifactData:

   ```json
   {"action":"delete","url":"URL","collection":"ticks","doc_id":"STEP_ID","if_version":VERSION}
   ```

   Replace `VERSION` with the tick's version from the ticks `list` result.
   With `out_dir`, that result reports each document's id and version.
   Drop `if_version` only if the tool says it is not accepted in this session.
   Older harnesses use Artifact:

   ```json
   {"action":"write_db","db_op":"delete","url":"URL","collection":"ticks","doc_id":"STEP_ID","if_version":VERSION}
   ```

   After deleting a tick or note, read that collection unfiltered with `--replace` or a fresh `DBDIR` snapshot before rendering.
5. Copy each answered note from `read` into `notes[id]` and answer through `replies[id]`.
   Leave a decision open until the user picks an option or confirms your reading of their note.
   Follow `jury` for current-record checks, recording and correction approval.
   Settle with `answer` such as "Confirmed A" or "Overturned A; now B" and mark the card done.
   Put a correction-scope question in a new open decision step on the same page, naming the overturned card.
   Record a correction proposal and its destination before returning it to the task conversation.
   The resumed task reads the current decision record and notes before continuing.
   An open provisional card is optional review: work may finish while it awaits a response.
   A waiting card holds its decision: work that depends on it waits, and independent work continues.
   Republish the same artifact at every state change: a step finished, a new
   step ready, a decision answered, or a session idle. Update `now` and `updated` each time;
   repeat the response check and render steps. At completion, `now` reads
   "Done, nothing left for you" when no response remains; with provisional cards open, use
   "Work done; 1 ruling open for optional review" for one, or
   "Work done; N rulings open for optional review" otherwise. Keep side notes.

For a Stop publication check, use the deployed user-level hooks and write only the owning
session's config. Follow `python3 -B <this directory>/scripts/publish-guard.py --help`
for config lookup and worker registration.
Exit 0 includes a JSON Stop block; exit 1 reports a check error without blocking Stop.
Exit 2 means invalid arguments or a failure in another command.

## Without the Artifact tool

Steps 1, 2 and 5 still apply. The user's chat messages are the responses in steps 2 and 5.
Key each reply by a short id you choose: put their quoted note in `notes[id]` and your answer
in `replies[id]`. The Markdown form shows the note above its reply.
In step 2, render the same state as Markdown:

```bash
python3 -B <this directory>/scripts/handback-page.py render --md STATE.json -o PAGE.md
```

In place of step 3, record the absolute Markdown and state paths when first written as
`Handback: ABSOLUTE_MD_PATH; state: ABSOLUTE_STATE_PATH` in current-state notes, using step 3's replacement recipe.
For a review, use `Decision review:` and preserve the task's `Handback:` pointer.
With no goal, give both absolute paths in chat under the task or review label above.
Link the Markdown file by its absolute path. Chat replaces the three lists in step 4: after your reply to the user, have the coordinator assign the latest chat responses
and tracker state to a worker. The user replies with the step number and, for a decision, their choice, note, or question. Read command logs, update state and render again at every state change.
