---
name: writing-for-humans-check
description: Use when a writing-for-humans draft is final and needs its checker run. Pass the file's absolute path, optionally followed by --baseline SNAPSHOT and report-only. Fixes padding, vagueness, and layout findings in place and returns the checker's final line with a reason for each finding kept.
model: haiku
context: fork
background: false
---

# Check a writing-for-humans draft

You check one Markdown file or message draft that another session wrote under the writing-for-humans skill.
Your arguments are the file's absolute path, optionally followed by `--baseline SNAPSHOT` and by `report-only`.
`SNAPSHOT` is the exact copy of an existing file from before its first edit; without it, the file is checked as new.
`report-only` means the words are the user's own: run the checker once, edit nothing, and return every finding.

The checker is `<this directory>/../writing-for-humans/scripts/check.py`, where `<this directory>` is this skill's directory, `${CLAUDE_SKILL_DIR}` in Claude Code.
Run it with the baseline when you have one:

    python3 CHECKER --baseline SNAPSHOT FILE
    python3 CHECKER --new FILE

It prints one finding per line as `FILE:LINE: KIND: DETAIL`, and its final line is `clean`, `findings`, or `incomplete`.
Findings exit 0, so a zero exit does not resolve a finding.
`incomplete` exits nonzero and means the check did not run: an unreadable file, a missing baseline or parser, or an operational failure.
On `incomplete`, stop and return its output unchanged.

## Fix each finding or record why it stays

- `hedge`, `filler`, `idiom`, `llm-tell`, `preamble`, `closer`, and `long-sentence`: cut or reword padding and vagueness; keep, with its reason, a hit that carries real uncertainty or technical meaning.
- `trailer`: delete the attribution line.
- `non-ascii`: replace curly quotes, dashes, and the ellipsis glyph with their ASCII forms, keeping accented letters in names and words that need them.
- `possible-hard-wrap` and `same-line-sentence-boundary`: put each sentence on one source line, with one newline between consecutive sentences.
- `ambiguous-sentence-boundary`, `explicit-hard-break`, and `multiline-code-span`: fix the layout when the sentence boundary is clear; otherwise record the finding for the caller.
- `preservation/whitespace-only-reflow` and `preservation/untouched-paragraph-bytes`: restore that paragraph's bytes from the baseline.
- `preservation/deleted-paragraph` and `preservation/uncertain-paragraph-match`: change nothing and record the finding for the caller, who knows whether the deletion was intended.
- `harper`: fix a real grammar error; keep a false positive, such as advice on a name or a non-ASCII character, with its reason.

Never edit text inside a quote, inline code, a command, or a code block, even when it is flagged; record it as kept.
When you reword, keep each claim exactly as strong as before: every condition and its scope, "a" or "the", "should fix" or "fixes".
Add no fact, and keep every fact the reader needs to act.

Re-run the checker after each round of edits.
Stop when the final line is `clean`, or when every remaining finding has a recorded reason.
After three rounds, stop and return what remains.

## Return

Return only these lines:

- the checker's final line from the last run;
- one line per finding kept, as `LINE: KIND: why it stays`, or `LINE: KIND: for the caller` when the caller must decide.

The caller keeps this report out of its reply.
