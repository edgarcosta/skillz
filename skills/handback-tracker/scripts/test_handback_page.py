import copy
from datetime import datetime, timedelta, timezone
import hashlib
from html import escape
from html.parser import HTMLParser
import importlib.util
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).with_name("handback-page.py")


class OptionLines(HTMLParser):
    def __init__(self, output):
        super().__init__()
        self.depth = 0
        self.options = None
        self.lines = []
        self.parts = []
        self.feed(output)

    def handle_starttag(self, tag, attrs):
        if tag in ("meta", "input"):
            return
        self.depth += 1
        if ("class", "options") in attrs:
            self.options = self.depth

    def handle_endtag(self, tag):
        if self.options is not None:
            if self.depth == self.options + 1:
                self.lines.append("".join(self.parts).strip())
                self.parts = []
            elif self.depth == self.options:
                self.options = None
        self.depth -= 1

    def handle_data(self, data):
        if self.options is not None:
            self.parts.append(data)


class ShortDecisionsTest(unittest.TestCase):
    def render(self, updates, markdown=False):
        step = {
            "id": "release-choice", "num": 7, "kind": "decision", "status": "open", "priority": "medium", "scope": "single",
            "direct": {"reason": "action", "text": "Starting the release uses your approval."},
            "title": "Start the ready work?", "context": "The release is waiting. Start ready work or wait? Waiting keeps that work idle.",
            "recommendation": "Start ready work. Waiting delays it.",
            "options": [{"id": "A", "label": "Start ready work"}],
        }
        step.update(updates)
        state = {"title": "Release tracker", "goal": "Finish release", "now": "Choose next work",
                 "updated": "2026-12-03", "steps": [step], "after": [], "sessions": [],
                 "done": [], "side_notes": []}
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as directory:
            source = Path(directory) / "state.json"
            output = Path(directory) / ("page.md" if markdown else "page.html")
            source.write_text(json.dumps(state))
            command = [sys.executable, "-B", str(SCRIPT), "render", str(source), "-o", str(output)]
            if markdown:
                command.append("--md")
            result = subprocess.run(command, capture_output=True, text=True)
            return result, output.read_text() if output.exists() else ""

    def test_pipe_table_keeps_cells_and_surrounding_prose(self):
        table = ("| Platform | Archive | Notes |\n"
                 "|---|:---:|---|\n"
                 "| Linux | `tool.tar.gz` | [Download](https://example.com/linux) |\n"
                 "| macOS | <script> | A & B |\n"
                 "| Windows | `tool.zip` | example/project#12 |")
        context = "Compare platforms.\n" + table + "\nKeep the release pending."
        for markdown in (False, True):
            with self.subTest(markdown=markdown):
                result, output = self.render({"context": context}, markdown)
                self.assertEqual(result.returncode, 0, result.stderr)
                if markdown:
                    self.assertIn("Compare platforms.\n\n" + table + "\n\nKeep the release pending.", output)
                else:
                    expected = ('<table><thead><tr><th>Platform</th><th>Archive</th><th>Notes</th></tr></thead>'
                                '<tbody><tr><td>Linux</td><td><code>tool.tar.gz</code></td>'
                                '<td><a href="https://example.com/linux">Download</a></td></tr>'
                                '<tr><td>macOS</td><td>&lt;script&gt;</td><td>A &amp; B</td></tr>'
                                '<tr><td>Windows</td><td><code>tool.zip</code></td>'
                                '<td><a href="https://github.com/example/project/issues/12">example/project#12</a>'
                                '</td></tr></tbody></table>')
                    self.assertIn(expected, output)
                    self.assertIn('<p>Compare platforms.</p>', output)
                    self.assertIn('<p>Keep the release pending.</p>', output)

    def test_inline_code_keeps_backticks_and_mixed_text_literal(self):
        for context, content in (("`` echo `date` ``", " echo `date` "),
                                 ("`Open https://example.com/ <tag>`", "Open https://example.com/ <tag>")):
            with self.subTest(context=context):
                result, output = self.render({"context": context})
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(output.count('<code>'), 1)
                self.assertEqual(output.count('</code>'), 1)
                self.assertNotIn('<a ', output)
                self.assertIn('<code>' + escape(content) + '</code>', output)

    def test_inline_url_is_linked_code(self):
        for url in ("https://github.com/example/project/issues/12?a=1&b=2",
                    "http://example.com/a_b"):
            for markdown in (False, True):
                with self.subTest(url=url, markdown=markdown):
                    result, output = self.render({"context": "`" + url + "`"}, markdown)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    if markdown:
                        self.assertIn("[`" + url + "`](" + url + ")", output)
                    else:
                        self.assertIn('<a href="' + escape(url) + '"><code>' + escape(url) + '</code></a>', output)
                        self.assertEqual(output.count('<code>'), 1)
                        self.assertEqual(output.count('</code>'), 1)

    def test_fenced_table_stays_plain_text(self):
        context = "```text\n| A | B |\n|---|---|\n| C | D |\n```"
        for markdown in (False, True):
            with self.subTest(markdown=markdown):
                result, output = self.render({"context": context}, markdown)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(context.replace("|", r"\|").replace("`", r"\`") if markdown else
                              '<p>' + context + '</p>', output)

    def test_context_cap_excludes_twelve_project_survey(self):
        table = "| Project | Architecture | Notes |\n|---|---|---|\n" + "\n".join(
            "| %s | %s | Release archive. |" % row for row in (
                ("Go", "amd64"), ("Rust", "x86_64"), ("Node.js", "x64"),
                ("Python", "x86_64"), ("Kubernetes", "amd64"), ("Docker", "x86_64"),
                ("Deno", "x86_64"), ("Bun", "x64"), ("Zig", "x86_64"),
                ("Julia", "x86_64"), ("Neovim", "x86_64"), ("Helix", "x86_64")))
        for markdown in (False, True):
            with self.subTest(markdown=markdown):
                result, output = self.render({"context": "Compare spellings.\n" + table}, markdown)
                self.assertEqual(result.returncode, 0, result.stderr)
                if markdown:
                    self.assertIn(table, output)
                else:
                    self.assertIn('<th>Project</th>', output)
                    self.assertEqual(output.count('<td>Release archive.</td>'), 12)
                for prose in ("word " * 61, "One. Two! Three? Four."):
                    result, _ = self.render({"context": prose + "\n" + table}, markdown)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn("context exceeds", result.stderr)

    def test_short_table_delimiters_render(self):
        for separator in ("|-|-|", "|--|--|", "|:-:|-:|"):
            table = "| A | B |\n" + separator + "\n| C | D |"
            for markdown in (False, True):
                with self.subTest(separator=separator, markdown=markdown):
                    result, output = self.render({"context": table}, markdown)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn(table if markdown else
                                  '<table><thead><tr><th>A</th><th>B</th></tr></thead>'
                                  '<tbody><tr><td>C</td><td>D</td></tr></tbody></table>', output)

    def test_pipe_line_without_separator_stays_prose(self):
        for markdown in (False, True):
            for context, escaped in (("A | B\nChoose either.", "A \\| B\nChoose either."),
                                     ("Option A |\n---", "Option A \\|\n\\---")):
                with self.subTest(markdown=markdown, context=context):
                    result, output = self.render({"context": context}, markdown)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn(escaped if markdown else '<p>' + context + '</p>', output)

    def test_render_rejects_each_overlong_open_decision_field(self):
        cases = [
            ({"title": "word " * 16}, "title"),
            ({"context": "word " * 61}, "context"),
            ({"context": "One. Two! Three? Four."}, "context"),
            ({"recommendation": "One. Two! Three?"}, "recommendation"),
            ({"options": [{"id": "A", "label": "word " * 13}]}, "options.A.label"),
            ({"options": [{"id": "A", "label": "word " * 13, "proposed": True}]}, "options.A.label"),
        ]
        for markdown in (False, True):
            for updates, field in cases:
                with self.subTest(markdown=markdown, field=field, updates=updates):
                    result, output = self.render(updates, markdown)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn("release-choice", result.stderr)
                    self.assertIn(field, result.stderr)
                    self.assertEqual(output, "")

    def test_conversion_keeps_long_proposal_renderable_with_its_vote(self):
        proposal = "Start the two smallest fixes now and hold the third until the release approval lands"
        state = {"title": "Release tracker", "goal": "Finish release", "now": "Review choices",
                 "updated": "2026-12-03", "after": [], "sessions": [], "done": [], "side_notes": [],
                 "steps": [{"id": "choice", "num": 1, "kind": "decision", "status": "open", "priority": "medium", "scope": "single",
                            "title": "Start ready work?", "recommendation": "Start ready work.",
                            "options": [{"id": "A", "label": "Start ready work"}],
                            "jury": {"lines": [{"juror": "blue", "model": "reviewer"}]}}]}
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as directory:
            work = Path(directory)
            source, converted = work / "scaffold.json", work / "converted.json"
            question, reply = work / "question.txt", work / "reply.txt"
            source.write_text(json.dumps(state))
            question.write_text("Should ready work start while the release waits?")
            reply.write_text("PICK choice: new: " + proposal + "\nREASON choice: Keep work moving.\nEND\n")
            result = subprocess.run([sys.executable, "-B", str(SCRIPT), "jury", str(source),
                                     "--question", str(question), "--sentinel", "END",
                                     "--reply", "blue=" + str(reply), "-o", str(converted)],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            state = json.loads(converted.read_text())
            step = state["steps"][0]
            self.assertLessEqual(len(step["options"][1]["label"].split()), 12)
            self.assertEqual(step["jury"]["support"][0]["option"], "B")
            for markdown in (False, True):
                output = work / ("page.md" if markdown else "page.html")
                command = [sys.executable, "-B", str(SCRIPT), "render", str(converted), "-o", str(output)]
                if markdown:
                    command.append("--md")
                result = subprocess.run(command, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                page = output.read_text()
                self.assertIn(step["options"][1]["label"], page)
                self.assertIn("Proposed by: Blue", page)
                self.assertIn("PICK choice: new: " + proposal, page)

    def test_limits_allow_boundaries_and_keep_source_evidence(self):
        exact_question = "Question sentence. " * 80
        boundary = {"title": "word " * 15,
                    "context": " ".join(["word"] * 58) + ". Next? Last!",
                    "options": [{"id": "A", "label": "word " * 12}],
                    "question": exact_question}
        long_done = {"status": "done", "answer": "Confirmed A", "title": "word " * 16,
                     "context": "Sentence. " * 61, "recommendation": "Sentence. " * 3,
                     "options": [{"id": "A", "label": "word " * 13}]}
        for markdown in (False, True):
            for updates in (boundary, long_done, {"context": "See https://example.org/release. Choose A? Waiting leaves work idle."}):
                with self.subTest(markdown=markdown, updates=updates):
                    result, output = self.render(updates, markdown)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    if updates is boundary:
                        self.assertIn(exact_question, output)


class FinishedCardsTest(unittest.TestCase):
    def test_open_actions_appear_first_in_priority_order(self):
        decision = {
            "id": "choice", "num": 4, "kind": "decision", "status": "open", "priority": "medium", "scope": "single",
            "direct": {"reason": "intent", "text": "Only you can choose your preferred path."},
            "title": "Choose a path", "recommendation": "Use A",
            "options": [{"id": "A", "label": "First path"}],
        }
        jury = copy.deepcopy(decision)
        jury.update(id="jury", num=3, title="Review the ruling", priority="high", priority_reason="Release blocked.")
        jury["jury"] = {"lines": [{
            "juror": "amber", "model": "reviewer", "pick": "PICK jury: A",
            "reason": "REASON jury: Shortest path",
        }]}
        command = {
            "id": "run", "num": 2, "kind": "command", "status": "open", "priority": "medium",
            "title": "Run a command", "where": "Local shell", "why": "Produce output",
            "success": "Output exists", "command": "echo output",
        }
        finished = copy.deepcopy(decision)
        finished.update(id="settled", num=1, status="done", answer="Confirmed A")
        state = {
            "title": "Release tracker", "goal": "Finish release", "now": "Review steps",
            "updated": "2026-11-19", "steps": [decision, finished, jury, command],
            "groups": [],
            "after": [{"num": 5, "owner": "You", "title": "Run the next command"}],
            "sessions": [], "done": [], "side_notes": [],
        }
        for markdown in (False, True):
            with self.subTest(markdown=markdown):
                with tempfile.TemporaryDirectory(dir=Path.cwd()) as directory:
                    source = Path(directory) / "state.json"
                    output = Path(directory) / ("page.md" if markdown else "page.html")
                    source.write_text(json.dumps(state), encoding="utf-8")
                    args = [sys.executable, "-B", str(SCRIPT), "render", str(source), "-o", str(output)]
                    if markdown:
                        args.append("--md")
                    result = subprocess.run(args, capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    content = output.read_text(encoding="utf-8")
                    if markdown:
                        self.assertEqual(next(line for line in content.splitlines() if line.startswith("## ")),
                                         "## Needs you")
                        first = content.split("## Needs you\n", 1)[1].split("## After that", 1)[0]
                        self.assertEqual([line.split(". ", 1)[0].lstrip("# ") for line in first.splitlines()
                                          if line.startswith("### ")], ["3", "2", "4"])
                        self.assertIn("Reply in chat with the step number", first)
                        self.assertIn("- Step 5: You: Run the next command", content)
                    else:
                        self.assertIn('<section><h2>Needs you</h2>', content)
                        first = content.split('<section><h2>Needs you</h2>', 1)[1].split('</section>', 1)[0]
                        cards = [part.split('"', 1)[0] for part in first.split('data-step="')[1:]]
                        self.assertEqual(cards, ["jury", "run", "choice"])
                        self.assertEqual([part.split('"', 1)[0] for part in first.split('data-num="')[1:]],
                                         ["3", "2", "4"])
                        self.assertEqual(first.count('data-option="A"'), 2)
                        self.assertEqual(first.count('class="tick"'), 1)
                        self.assertEqual(content.count('<li value="5" data-num="5">'), 1)
                    self.assertNotIn("Review choices", first)
                    self.assertEqual(content.count('1. Choose a path'), 1)
                    self.assertEqual(json.loads(source.read_text(encoding="utf-8")), state)

    def test_open_groups_and_ungrouped_steps_follow_priority_order(self):
        steps = [{
            "id": str(num), "num": num, "kind": "decision", "status": "open", "priority": "medium", "scope": "single",
            "direct": {"reason": "intent", "text": "Only you can choose your preferred path."},
            "title": "Choose path %d" % num, "recommendation": "Use A",
            "options": [{"id": "A", "label": "First path"}],
        } for num in range(1, 8)]
        steps[1].update(priority="high", priority_reason="Deadline today.")
        steps[6].update(priority="high", priority_reason="Deadline today.")
        steps[4].update(status="done", answer="Confirmed A")
        state = {
            "title": "Release tracker", "goal": "Finish release", "now": "Review steps",
            "updated": "2026-11-19", "steps": list(reversed(steps)),
            "groups": [
                {"title": "Questions for you", "steps": ["6", "7"]},
                {"title": "Finished choices", "steps": ["5"]},
                {"title": "Review choices", "steps": ["3", "4"]},
            ],
            "after": [], "sessions": [], "done": [], "side_notes": [],
        }
        for markdown in (False, True):
            with self.subTest(markdown=markdown):
                with tempfile.TemporaryDirectory(dir=Path.cwd()) as directory:
                    source = Path(directory) / "state.json"
                    output = Path(directory) / ("page.md" if markdown else "page.html")
                    source.write_text(json.dumps(state), encoding="utf-8")
                    args = [sys.executable, "-B", str(SCRIPT), "render", str(source), "-o", str(output)]
                    if markdown:
                        args.append("--md")
                    result = subprocess.run(args, capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    content = output.read_text(encoding="utf-8")
                    if markdown:
                        first = content.split("## Needs you\n", 1)[1].split("## After that", 1)[0]
                        numbers = [line.split(". ", 1)[0].lstrip("# ") for line in first.splitlines()
                                   if line.startswith("#### ")]
                        headings = [line[4:] for line in first.splitlines() if line.startswith("### ")]
                    else:
                        first = content.split('<section><h2>Needs you</h2>', 1)[1].split('</section>', 1)[0]
                        numbers = [part.split('"', 1)[0] for part in first.split('data-step="')[1:]]
                        headings = [part.split('>', 1)[1].split('</h3>', 1)[0]
                                    for part in first.split('<h3 ')[1:]]
                    self.assertEqual(numbers, ["2", "7", "6", "1", "3", "4"])
                    self.assertEqual(headings, ["Other steps", "Questions for you", "Other steps", "Review choices"])
                    self.assertNotIn("Finished choices", first)
                    self.assertEqual(json.loads(source.read_text(encoding="utf-8")), state)

    def test_jury_recommendation_accepts_its_display_label(self):
        step = {
            "id": "choice", "num": 1, "kind": "decision", "status": "done",
            "title": "Choose a path", "answer": "Confirmed B",
            "options": [{"id": "B", "label": "Second path"}],
            "jury": {
                "lines": [{"juror": "amber", "model": "reviewer", "pick": "PICK choice: B",
                           "reason": "REASON choice: Keep the bounded search."}],
                "support": [{"juror": "amber", "option": "B", "conditional": False, "outcome": ""}],
            },
        }
        for prefix, marker in (("Mine:", "recommended"), ("Mine (no vote):", "Mine")):
            step["recommendation"] = prefix + " B: Keep the bounded search."
            for markdown in (False, True):
                with self.subTest(prefix=prefix, markdown=markdown):
                    output = self.render(step, markdown)
                    options = ([line[2:] for line in output.splitlines() if line.startswith("- ")]
                               if markdown else OptionLines(output).lines)
                    self.assertIn(marker, options[0])
                    self.assertEqual(output.count("Mine (no vote):"), int(marker == "Mine"))
                    self.assertEqual(output.count("B: Keep the bounded search."), 1)

    def test_options_show_stored_support_and_keep_full_evidence_below(self):
        step = {
            "id": "choice", "num": 1, "kind": "decision", "status": "open", "priority": "medium", "scope": "single",
            "title": "Choose a path", "recommendation": "Use B: Keep the bounded search.",
            "options": [{"id": oid, "label": label} for oid, label in
                        [("A", "First path"), ("B", "Second path"), ("C", "Third path")]],
            "jury": {
                "lines": [
                    {"juror": "amber", "model": "reviewer", "pick": "PICK choice: A",
                     "reason": "REASON choice: Retain the public API."},
                    {"juror": "blue", "model": "reviewer",
                     "pick": "PICK choice: B if cost < 5 & results match",
                     "reason": "REASON choice: Bound the search cost."},
                    {"juror": "coral", "model": "reviewer", "pick": "PICK choice: A or B",
                     "reason": "REASON choice: This source has no resolved support."},
                    {"juror": "denim", "model": "reviewer", "pick": "PICK choice: A",
                     "reason": "REASON choice: Keep existing callers working."},
                ],
                "support": [
                    {"juror": "amber", "option": "A", "conditional": False, "outcome": ""},
                    {"juror": "blue", "option": "B", "conditional": True, "outcome": ""},
                    {"juror": "coral", "option": None, "conditional": False,
                     "outcome": "unmatched pick"},
                    {"juror": "denim", "option": "A", "conditional": False, "outcome": ""},
                ],
            },
        }
        for status in ("open", "done"):
            step["status"] = status
            if status == "done":
                step["answer"] = "Confirmed B"
            for markdown in (False, True):
                with self.subTest(status=status, markdown=markdown):
                    output = self.render(step, markdown)
                    options = ([line[2:] for line in output.splitlines() if line.startswith("- ")]
                               if markdown else OptionLines(output).lines)
                    self.assertEqual(len(options), 3)
                    self.assertIn("Amber", options[0])
                    self.assertIn("Denim", options[0])
                    self.assertNotIn("coral", " ".join(options))
                    self.assertIn("Blue (if ...", options[1])
                    self.assertIn("recommended", options[1])
                    self.assertNotIn("Mine", options[0])
                    self.assertEqual(options[2], "C: Third path")
                    self.assertIn("cost < 5 & results match" if markdown else
                                  "cost &lt; 5 &amp; results match", output)
                    self.assertEqual(output.count(step["recommendation"]), 1)
                    self.assertLess(output.index("Third path"), output.index(step["recommendation"]))
                    self.assertLess(output.index(step["recommendation"]), output.index("Juror advice"))
                    evidence = output.split("Juror advice", 1)[1]
                    for row in step["jury"]["lines"]:
                        for field in ("pick", "reason"):
                            self.assertIn(row[field] if markdown else escape(row[field]), evidence)

    def test_recommendation_markers_belong_to_the_named_option(self):
        step = {
            "id": "choice", "num": 1, "kind": "decision", "status": "open", "priority": "medium", "scope": "single",
            "direct": {"reason": "intent", "text": "Only you can choose your preferred path."},
            "title": "Choose a path",
            "options": [{"id": "A", "label": "First path"}, {"id": "B", "label": "Second path"}],
        }
        for status in ("open", "done"):
            step["status"] = status
            if status == "done":
                step["answer"] = "Confirmed B"
            for recommendation, option, detail in [
                ("B", "B", False), ("Use B", "B", False),
                ("B: Keep the bounded search.", "B", True),
                ("Provisional B; keep A available.", "B", True),
                ("Panel majority: B, 3 of 4", "B", True),
                ("Panel majority: none, 2 for A and 2 for B", None, True),
                ("Leave a note about A or B.", None, True),
            ]:
                step["recommendation"] = recommendation
                for markdown in (False, True):
                    with self.subTest(status=status, markdown=markdown, recommendation=recommendation):
                        output = self.render(step, markdown)
                        options = ([line[2:] for line in output.splitlines() if line.startswith("- ")]
                                   if markdown else OptionLines(output).lines)
                        self.assertEqual(len(options), 2)
                        self.assertEqual(options[0], "A: First path")
                        self.assertEqual(("panel majority" if recommendation.startswith("Panel majority:") else "recommended") in options[1], option == "B")
                        self.assertNotIn("Backed by", " ".join(options))
                        self.assertNotIn("Mine", " ".join(options))
                        if detail:
                            self.assertEqual(output.count(recommendation), 1)
                            self.assertLess(output.index("Second path"), output.index(recommendation))
                        else:
                            self.assertNotIn("Recommendation:", output)

    def test_jury_options_recover_punctuated_picks_and_conditions(self):
        step = {
            "id": "choice", "num": 1, "kind": "decision", "status": "open", "priority": "medium", "scope": "single",
            "title": "Choose a path", "recommendation": "Panel majority: C, 4 of 4",
            "options": [{"id": "A", "label": "First path"}, {"id": "C", "label": "Third path"}],
            "jury": {"label": None, "lines": [
                {"juror": juror, "model": "reviewer", "pick": "PICK: " + pick,
                 "reason": "REASON: Keep a recoverable public table."}
                for juror, pick in [
                    ("Sol", "C, provided the public downloads work."),
                    ("Astra", "C, publishing once public downloads are verified."),
                    ("Fable", "C, conditioned on a verified public download."),
                    ("Opus", "C: publish a pinned table.")]],
            },
        }
        for status in ("open", "done"):
            step["status"] = status
            if status == "done":
                step["answer"] = "Confirmed C"
            for stored in (False, True):
                if stored:
                    step["jury"]["support"] = [
                        {"juror": row["juror"], "option": None, "conditional": False,
                         "outcome": "unmatched pick"} for row in step["jury"]["lines"]]
                else:
                    step["jury"].pop("support", None)
                for markdown in (False, True):
                    with self.subTest(status=status, stored=stored, markdown=markdown):
                        output = self.render(step, markdown)
                        options = ([line[2:] for line in output.splitlines() if line.startswith("- ")]
                                   if markdown else OptionLines(output).lines)
                        self.assertEqual(options[0], "A: First path")
                        for juror in ("Sol", "Astra", "Fable"):
                            self.assertIn(juror + " (if ...", options[1])
                        self.assertIn("Opus", options[1])
                        self.assertIn(" -- ", options[1])
                        self.assertIn("panel majority", options[1])
                        self.assertNotIn("Mine", output)
                        self.assertNotIn("unmatched pick", output)

    def test_converter_retains_conditions_on_punctuated_picks(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as directory:
            directory = Path(directory)
            step = {
                "id": "choice", "num": 1, "kind": "decision", "status": "open", "priority": "medium", "scope": "single",
                "title": "Choose a path", "recommendation": "A",
                "options": [{"id": "A", "label": "First path"}],
                "jury": {"label": None, "lines": [{"juror": "Sol", "model": "reviewer"}]},
            }
            state = {"title": "Decision tracker", "goal": "Pick a path", "now": "Review choices",
                     "updated": "2026-11-15", "steps": [step], "after": [], "sessions": [],
                     "done": [], "side_notes": []}
            source, question, reply, output = [directory / name for name in
                                              ("state.json", "question.txt", "reply.txt", "out.json")]
            source.write_text(json.dumps(state))
            question.write_text("Choose a recoverable home.")
            picks = ("A if downloads work", "A, provided downloads work", "A, on condition that downloads work",
                         "A, with ownership confirmed before transfer", "A, conditional on downloads working",
                         "A - use the public table, subject to proving access",
                         "A: recommend stopping only after acceptance",
                         "A; reopen as B when a model-lookup caller appears")
            for pick, fence in [(pick, "") for pick in picks] + [("A", "```"), ("A", "```text")]:
                with self.subTest(pick=pick, fence=fence):
                    block = "PICK: " + pick + "\nREASON: Keep the table recoverable.\n"
                    if fence:
                        block = fence + "\n" + block + "```\nPICK: A\nREASON: Ignore later evidence.\n"
                    reply.write_text(block + "END\n")
                    result = subprocess.run([sys.executable, "-B", str(SCRIPT), "jury", str(source),
                        "--question", str(question), "--sentinel", "END", "--reply", "Sol=" + str(reply),
                        "-o", str(output)], capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    support = json.loads(output.read_text())["steps"][0]["jury"]["support"]
                    self.assertEqual(support, [{"juror": "Sol", "option": "A",
                        "conditional": pick != "A", "outcome": ""}])

    def test_converter_resolves_pick_separators_and_qualifiers(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as directory:
            directory = Path(directory)
            step = {
                "id": "choice", "num": 1, "kind": "decision", "status": "open", "priority": "medium", "scope": "single",
                "title": "Choose a path", "recommendation": "A",
                "options": [{"id": "A", "label": "First path"}, {"id": "B", "label": "Second path"}],
                "jury": {"lines": [{"juror": "Sol", "model": "reviewer"}]},
            }
            state = {"title": "Decision tracker", "goal": "Pick a path", "now": "Review choices",
                     "updated": "2026-12-08", "steps": [step], "after": [], "sessions": [],
                     "done": [], "side_notes": []}
            source, question, reply, output = [directory / name for name in
                                              ("state.json", "question.txt", "reply.txt", "out.json")]
            question.write_text("Choose a path.")
            for label, pick, option, conditional in (
                    ("Q2", "A.", "A", False),
                    ("Q1", "B, with numerical bounds selected from workload and memory measurements.", "B", True),
                    ("Q1", "B; select explicit bounds from measured workload needs and a finite guest-memory budget.", "B", True),
                    ("Q3", "A, conditional on verified overlapping capacity and isolated replacement routing.", "A", True),
                    ("Q1", "A, once /info on the live service confirms 90 days", "A", True),
                    ("Q3", "A", "A", False),
                    ("Q1", "A unless space", "A", True),
                    ("Q1", "A IF space", "A", True),
                    ("Q1", "A if", "A", True),
                    ("Q1", "Z.", None, False)):
                with self.subTest(label=label, pick=pick):
                    step["jury"]["label"] = label
                    source.write_text(json.dumps(state))
                    pick_line = "PICK " + label + ": " + pick
                    reply.write_text(pick_line + "\nREASON " + label + ": Keep work recoverable.\nEND\n")
                    result = subprocess.run([sys.executable, "-B", str(SCRIPT), "jury", str(source),
                        "--question", str(question), "--sentinel", "END", "--reply", "Sol=" + str(reply),
                        "-o", str(output)], capture_output=True, text=True)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    jury = json.loads(output.read_text())["steps"][0]["jury"]
                    self.assertEqual(jury["support"], [{"juror": "Sol", "option": option,
                        "conditional": conditional, "outcome": "" if option else "unmatched pick"}])
                    self.assertEqual(jury["lines"][0]["pick"], pick_line)

    def test_proposed_option_names_its_endorser_once(self):
        step = {
            "id": "choice", "num": 1, "kind": "decision", "status": "done",
            "title": "Choose a path", "recommendation": "B", "answer": "Confirmed B",
            "options": [{"id": "A", "label": "First path"},
                        {"id": "B", "label": "Second path", "proposed": True}],
            "jury": {"lines": [{"juror": "Opus", "model": "reviewer",
                "pick": "PICK choice: new: Second path", "reason": "REASON choice: Keep it recoverable."}]},
        }
        for markdown in (False, True):
            with self.subTest(markdown=markdown):
                output = self.render(step, markdown)
                options = ([line[2:] for line in output.splitlines() if line.startswith("- ")]
                           if markdown else OptionLines(output).lines)
                self.assertEqual(options[1].count("Opus"), 1)
                self.assertIn("Proposed by: Opus; recommended", options[1])

    def test_finished_cards_keep_their_content_collapsed(self):
        decision = {
            "id": "choice", "num": 1, "kind": "decision", "status": "done",
            "title": "Choose a path", "answer": "Confirmed A", "context": "Choice context",
            "recommendation": "Use A", "options": [{"id": "A", "label": "First path"}],
            "question": "Which path?", "ruling": "Use the first path",
            "built": ["First path implemented"], "notes": {"n": "My note"},
            "replies": {"n": "Note answered"},
        }
        jury = copy.deepcopy(decision)
        jury["jury"] = {"lines": [{
            "juror": "amber", "model": "reviewer", "pick": "PICK choice: A",
            "reason": "REASON choice: Shortest path",
        }]}
        command = {
            "id": "run", "num": 1, "kind": "command", "status": "done",
            "title": "Run a command", "result": "Output checked", "where": "Local shell",
            "why": "Produce output", "success": "Output exists", "command": "echo output",
        }
        cases = [
            (command, ["Output checked", "Local shell", "Produce output", "Output exists", "echo output"]),
            ({k: command[k] for k in ("id", "num", "kind", "status", "title", "result")}, ["Output checked"]),
            (decision, ["Confirmed A", "Choice context", "Which path?", "recommended", "First path",
                        "Use the first path", "First path implemented", "My note", "Note answered"]),
            ({k: decision[k] for k in ("id", "num", "kind", "status", "title", "answer")}, ["Confirmed A"]),
            (jury, ["Confirmed A", "Which path?", "Amber; recommended", "PICK choice: A", "REASON choice: Shortest path",
                    "Use the first path", "First path implemented", "My note", "Note answered"]),
        ]
        for markdown in (False, True):
            for step, expected in cases:
                with self.subTest(markdown=markdown, kind=step["kind"], fields=sorted(step)):
                    output = self.render(step, markdown)
                    done = output.split("## Done so far" if markdown else '<div id="done-steps">', 1)[1]
                    self.assertIn("<details", done)
                    self.assertNotIn("<details open", done)
                    summary, body = done.split("</summary>", 1)
                    self.assertIn("1. " + step["title"], summary)
                    for value in expected:
                        self.assertNotIn(value, summary)
                        self.assertIn(value, body)
                    self.assertNotIn("<button", body)
                    self.assertNotIn("<form", body)

    def test_open_cards_stay_expanded(self):
        step = {
            "id": "pending", "num": 1, "kind": "decision", "status": "open", "priority": "medium", "scope": "single",
            "direct": {"reason": "intent", "text": "Only you can choose your preferred path."},
            "title": "Choose a path", "recommendation": "Use A",
            "options": [{"id": "A", "label": "First path"}],
        }
        self.assertIn('<details open class="step"', self.render(step, False))
        self.assertIn("Reply in chat with the step number", self.render(step, True))

    def render(self, step, markdown):
        state = {
            "title": "Release tracker", "goal": "Finish release", "now": "Review steps",
            "updated": "2026-11-12", "steps": [step], "after": [], "sessions": [],
            "done": [], "side_notes": [],
        }
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as directory:
            source = Path(directory) / "state.json"
            output = Path(directory) / ("page.md" if markdown else "page.html")
            source.write_text(json.dumps(state), encoding="utf-8")
            command = [sys.executable, "-B", str(SCRIPT), "render", str(source), "-o", str(output)]
            if markdown:
                command.append("--md")
            result = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            return output.read_text(encoding="utf-8")


class NamedReferencesTest(unittest.TestCase):
    def test_named_references_follow_the_state_repository(self):
        references = [
            ("PR 4440", "4440"), ("pull request 4441", "4441"), ("issue 929", "929"),
            ("pr #4442", "4442"), ("PuLl ReQuEsT #4443", "4443"), ("ISSUE #4336", "4336"),
            ("issue 4337", "4337"), ("PR 4444", "4444"),
        ]
        state = {
            "title": references[0][0], "goal": references[1][0], "now": references[2][0],
            "updated": "2026-12-03", "steps": [
                {"id": "publish", "num": 1, "kind": "command", "status": "open", "priority": "medium",
                 "title": references[3][0], "where": references[4][0], "why": references[5][0],
                 "success": references[6][0], "command": "echo 'PR 9001'"},
                {"id": "review", "num": 2, "kind": "decision", "status": "open", "priority": "medium", "scope": "single",
                 "direct": {"reason": "action", "text": "Accepting the fix uses your approval."},
                 "title": "Review the fix", "context": references[7][0],
                 "recommendation": "Use A", "options": [{"id": "A", "label": "Accept"}]},
            ], "after": [], "sessions": [], "done": [], "side_notes": [],
        }
        state["goal"] += (" [PR 80](https://example.com/review)"
                          " https://example.com/issue/81 Other/repo#82 #83 reissue 84")
        for repo in ("Magma-Maths/core", None):
            if repo:
                state["repo"] = repo
            else:
                state.pop("repo", None)
            for markdown in (False, True):
                with self.subTest(repo=repo, markdown=markdown):
                    with tempfile.TemporaryDirectory(dir=Path.cwd()) as directory:
                        source = Path(directory) / "state.json"
                        output = Path(directory) / ("page.md" if markdown else "page.html")
                        source.write_text(json.dumps(state), encoding="utf-8")
                        command = [sys.executable, "-B", str(SCRIPT), "render", str(source), "-o", str(output)]
                        if markdown:
                            command.append("--md")
                        result = subprocess.run(command, capture_output=True, text=True)
                        if not repo:
                            self.assertEqual(result.returncode, 2, result.stderr)
                            self.assertIn("goal", result.stderr)
                            self.assertFalse(output.exists())
                            continue
                        self.assertEqual(result.returncode, 0, result.stderr)
                        content = output.read_text(encoding="utf-8")
                    for label, number in references + [("#83", "83")]:
                        url = "https://github.com/Magma-Maths/core/issues/" + number
                        link = ("[%s](%s)" % (label, url) if markdown else
                                '<a href="%s">%s</a>' % (url, label))
                        self.assertIn(link, content)
                    external = ("[PR 80](https://example.com/review)" if markdown else
                                '<a href="https://example.com/review">PR 80</a>')
                    self.assertIn(external, content)
                    self.assertIn("https://example.com/issue/81", content)
                    self.assertIn("https://github.com/Other/repo/issues/82", content)
                    self.assertIn("reissue 84", content)
                    for number in ("80", "81", "82", "84", "9001"):
                        self.assertNotIn("https://github.com/Magma-Maths/core/issues/" + number, content)
                    self.assertIn("echo 'PR 9001'" if markdown else "echo &#x27;PR 9001&#x27;", content)


class PreviewsTest(unittest.TestCase):
    BODY = "Fixes **one** bug.\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n<script>alert(1)</script>\n"

    def test_done_command_ignores_missing_preview(self):
        for markdown in (False, True):
            with self.subTest(markdown=markdown):
                page, _ = self.render(markdown=markdown, finished=True)
                self.assertIn("Pull request opened", page)
                self.assertIn("gh pr create --body-file", page)
                self.assertNotIn('class="preview"', page)
                self.assertNotIn("Fixes **one** bug.", page)

    def test_preview_renders_markdown_above_its_command(self):
        page, _ = self.render(markdown=False)
        self.assertIn("&lt;script&gt;", page)
        self.assertNotIn("<script>alert", page)
        self.assertLess(page.index("<summary>PR body - "), page.index('class="command"'))
        markdown, _ = self.render(markdown=True)
        self.assertLess(markdown.index("> Fixes **one** bug."), markdown.index("```bash"))

    def test_send_step_names_each_draft_beside_its_preview_title(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as directory:
            previews = [
                {"title": "Reply", "path": str(Path(directory) / "reply & draft.md")},
                {"title": "Correction", "path": str(Path(directory) / "correction.md")},
            ]
            for preview in previews:
                Path(preview["path"]).write_text("Draft for Allan.\n", encoding="utf-8")
            for markdown in (False, True):
                with self.subTest(markdown=markdown):
                    page, _ = self.render(markdown=markdown, previews=previews)
                    headings = page.splitlines() if markdown else re.findall(r"<summary>(.*?)</summary>", page)
                    for preview in previews:
                        heading = next(line for line in headings if preview["title"] in line)
                        self.assertIn(preview["path"] if markdown else escape(preview["path"]), heading)

    @unittest.skipUnless(importlib.util.find_spec("markdown_it"), "markdown_it is not installed")
    def test_preview_formats_markdown_when_available(self):
        page, _ = self.render(markdown=False)
        self.assertIn("<strong>one</strong>", page)
        self.assertIn("<table>", page)

    def test_preview_with_relative_path_is_rejected(self):
        _, result = self.render(markdown=False, path="pr-body.md")
        self.assertEqual(result.returncode, 2)
        self.assertIn("command preview needs an absolute path: post", result.stderr)

    def test_preview_falls_back_to_plain_text_without_markdown_it(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as blocker:
            (Path(blocker) / "markdown_it.py").write_text('raise ImportError("blocked")\n', encoding="utf-8")
            page, _ = self.render(markdown=False, env={**os.environ, "PYTHONPATH": blocker})
        self.assertIn("<pre>\nFixes **one** bug.", page)
        self.assertNotIn("<strong>one</strong>", page)

    def render(self, markdown, path=None, env=None, finished=False, previews=None):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as directory:
            body = Path(directory) / "pr-body.md"
            body.write_text(self.BODY, encoding="utf-8")
            step = {
                "id": "post", "num": 1, "kind": "command", "status": "open", "priority": "medium",
                "title": "Open the pull request", "where": "Local shell", "why": "Publish the fix",
                "success": "The pull request exists", "command": "gh pr create --body-file " + str(body),
                "previews": [{"title": "PR body", "path": path or str(body)}],
            }
            if previews is not None:
                step.update(title="Send the drafts", command="Send both previewed texts to Allan.", previews=previews)
            if finished:
                step.update(status="done", result="Pull request opened")
                body.unlink()
            state = {
                "title": "Release tracker", "goal": "Finish release", "now": "Review steps",
                "updated": "2026-11-29", "steps": [step], "after": [], "sessions": [],
                "done": [], "side_notes": [],
            }
            source = Path(directory) / "state.json"
            output = Path(directory) / ("page.md" if markdown else "page.html")
            source.write_text(json.dumps(state), encoding="utf-8")
            command = [sys.executable, "-B", str(SCRIPT), "render", str(source), "-o", str(output)]
            if markdown:
                command.append("--md")
            result = subprocess.run(command, capture_output=True, text=True, env=env)
            if path is None:
                self.assertEqual(result.returncode, 0, result.stderr)
                return output.read_text(encoding="utf-8"), result
            return None, result

class PostingPreviewsTest(unittest.TestCase):
    COMMANDS = ("pr create", "pr edit", "pr comment", "pr review", "issue create",
                "issue comment", "issue edit", "release create", "api")
    API_RAW_FIELDS = ('-f "FIELD"', '-f"FIELD"', '-f="FIELD"', '--raw-field "FIELD"', '--raw-field="FIELD"')
    API_FIELDS = ('-F "FIELD"', '-F"FIELD"', '-F="FIELD"', '--field "FIELD"', '--field="FIELD"')

    def render(self, command, markdown, preview="matching", linked=False):
        with tempfile.TemporaryDirectory(dir=Path.home()) as directory:
            work = Path(directory)
            if "git push" in command:
                (work / "checkout").mkdir()
                subprocess.run(["git", "init", "-q", str(work)], check=True, capture_output=True)
                subprocess.run(["git", "-C", str(work), "remote", "add", "origin",
                                "git@github.com:example/project.git"], check=True, capture_output=True)
            body = work / "body draft.md"
            if linked:
                target = work / "physical" / "child"
                target.mkdir(parents=True)
                (work / "alias").symlink_to(target, target_is_directory=True)
                body = target.parent / body.name
            other = work / "other.md"
            body.write_text("The proposed body.\n", encoding="utf-8")
            other.write_text("An unrelated draft.\n", encoding="utf-8")
            step = {"id": "post", "num": 1, "kind": "command", "status": "open", "priority": "medium",
                    "title": "Post the draft", "where": "Local shell", "why": "Publish local-only fix/x from /repo",
                    "success": "The draft is posted",
                    "command": command.replace("DIRECTORY", str(work)).replace("BODY", str(body)).replace("RELATIVE", str(body.relative_to(Path.home())))}
            if preview != "missing":
                step["previews"] = [{"title": "Draft", "path": str(body if preview == "matching" else other)}]
            state = {"title": "Release tracker", "goal": "Finish release", "now": "Review steps",
                     "updated": "2026-12-03", "steps": [step], "after": [], "sessions": [],
                     "done": [], "side_notes": []}
            source, output = work / "state.json", work / "page"
            source.write_text(json.dumps(state), encoding="utf-8")
            args = [sys.executable, "-B", str(SCRIPT), "render", str(source), "-o", str(output)]
            result = subprocess.run(args + (["--md"] if markdown else []), capture_output=True, text=True)
            return result, output.read_text() if output.exists() else ""

    def test_relative_posting_paths_match_the_resolved_preview(self):
        commands = ["cd /unused &&\ncd DIRECTORY &&\ngh pr create -F 'body draft.md'",
                    "cd DIRECTORY/checkout &&\ngit push origin fix/x;\ncd DIRECTORY &&\ngh pr create -F 'body draft.md'",
                    "cd DIRECTORY && gh pr edit --body-file='body draft.md'",
                    "cd DIRECTORY && gh api repos/o/r/issues -F 'body=@body draft.md'",
                    "cd DIRECTORY && gh release create v1 --notes-file 'body draft.md'"]
        for command in commands:
            for markdown in (False, True):
                with self.subTest(command=command, markdown=markdown):
                    result, page = self.render(command, markdown)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn('The proposed body.', page)
                    result, page = self.render(command, markdown, 'unrelated')
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn('missing preview', result.stderr)
                    self.assertIn('body draft.md', result.stderr)
                    self.assertEqual(page, '')

    def test_relative_parent_after_symlink_cd_matches_the_file_opened(self):
        command = "cd DIRECTORY/alias && gh pr create -F '../body draft.md'"
        for markdown in (False, True):
            with self.subTest(markdown=markdown):
                result, page = self.render(command, markdown, linked=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('The proposed body.', page)
                result, page = self.render(command, markdown, preview='unrelated', linked=True)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn('missing preview', result.stderr)
                self.assertEqual(page, '')

    def test_absolute_posting_preview_survives_directory_state_changes(self):
        command = "cd DIRECTORY &&\ngit push origin fix/x;\ngh pr create -F 'BODY'"
        for markdown in (False, True):
            with self.subTest(markdown=markdown):
                result, page = self.render(command, markdown)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('The proposed body.', page)

    def test_ambiguous_directory_changes_cannot_select_a_preview(self):
        for prefix in ('cd relative &&', '(cd DIRECTORY) &&', 'cd DIRECTORY;', 'pushd DIRECTORY &&'):
            for markdown in (False, True):
                with self.subTest(prefix=prefix, markdown=markdown):
                    result, page = self.render(prefix + "\ngh pr create -F 'body draft.md'", markdown)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn('posting-shell-state', result.stderr)
                    self.assertEqual(page, '')

    def test_render_rejects_missing_or_unrelated_body_previews(self):
        commands = ['gh ' + command + ' ' + ('--input' if command == 'api' else
                    '--notes-file' if command == 'release create' else '--body-file') + ' "BODY"'
                    for command in self.COMMANDS]
        commands += ['gh api repos/owner/repo/issues ' + flag.replace('FIELD', key + '=@BODY')
                     for flag in self.API_FIELDS for key in ('body', 'description')]
        for command in commands:
            for preview in ("missing", "unrelated"):
                for markdown in (False, True):
                    with self.subTest(command=command, preview=preview, markdown=markdown):
                        result, page = self.render('echo ready && ' + command, markdown, preview)
                        self.assertEqual(result.returncode, 2, result.stderr)
                        self.assertIn("post", result.stderr)
                        self.assertIn("body draft.md", result.stderr)
                        self.assertEqual(page, "")

    def test_render_rejects_inline_bodies_even_with_a_preview(self):
        for command in self.COMMANDS:
            if command == 'api':
                bodies = tuple(flag.replace('FIELD', 'body=Proposed text')
                               for flag in self.API_RAW_FIELDS + self.API_FIELDS)
                bodies += tuple(flag.replace('FIELD', 'body=@BODY') for flag in self.API_RAW_FIELDS)
            elif command == 'release create':
                bodies = ('-n "Proposed text"', '--notes="Proposed text"', '-nProposed')
            else:
                bodies = ('-b "Proposed text"', '--body="Proposed text"', '-bProposed')
            for body in bodies:
                for markdown in (False, True):
                    with self.subTest(command=command, body=body, markdown=markdown):
                        result, page = self.render('gh ' + command + ' ' + body, markdown)
                        self.assertEqual(result.returncode, 2, result.stderr)
                        self.assertIn("post", result.stderr)
                        self.assertIn("inline body", result.stderr)
                        self.assertEqual(page, "")

    def test_render_accepts_matching_previews_and_commands_without_bodies(self):
        commands = ['gh ' + command + ' ' + ('--notes-file' if command == 'release create' else '--body-file') + ' "BODY"'
                    for command in self.COMMANDS[:-1]]
        commands += ['gh api repos/owner/repo/issues --input="BODY"',
                     'gh api repos/owner/repo/issues -F "body=@BODY" -F active=true',
                     'gh pr create -F ~/"RELATIVE"', 'gh release create v1.0 -F "BODY"',
                     'gh pr create -F"BODY"', 'gh issue comment -F "BODY"',
                     'gh pr edit --body-file="BODY"', 'gh pr review --approve',
                     'gh pr edit --add-label documentation', 'echo \'gh pr comment --body text\'']
        commands += ['gh api repos/owner/repo/issues ' + flag.replace('FIELD', field)
                     for flag in self.API_FIELDS for field in ('body=@BODY', 'description=@BODY', 'active=true')]
        commands += ['gh api repos/owner/repo/issues ' + flag.replace('FIELD', field)
                     for flag in self.API_RAW_FIELDS for field in ('description=@BODY', 'active=true')]
        for command in commands:
            for markdown in (False, True):
                with self.subTest(command=command, markdown=markdown):
                    result, page = self.render(command, markdown)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn("The proposed body.", page)


class WaitingDecisionsTest(unittest.TestCase):
    def card(self, sid, num, ruling, **extra):
        step = {
            "id": sid, "num": num, "kind": "decision", "status": "open", "priority": "medium", "scope": "single",
            "title": "Choose path " + sid, "recommendation": "Use A",
            "options": [{"id": "A", "label": "First path"}, {"id": "B", "label": "Second path"}],
            "jury": {"label": "F", "lines": [
                {"juror": "amber", "model": "reviewer", "pick": "PICK F: A", "reason": "REASON F: Smaller change"},
                {"juror": "blue", "model": "checker", "pick": "PICK F: B", "reason": "REASON F: Clearer names"}]},
            "ruling": ruling,
        }
        step.update(extra)
        return step

    def state(self):
        held = "Not applied (2026-11-29T12:00:00Z): The panel split two to two."
        applied = "Provisional A (2026-11-29T12:00:00Z): Three of four picked A."
        return {
            "title": "Release tracker", "goal": "Finish release", "now": "Continue independent work.",
            "updated": "2026-11-29", "after": [], "sessions": [], "done": [], "side_notes": [],
            "steps": [
                self.card("held", 4, held, waiting=True, priority=2),
                self.card("review", 2, applied, priority="high", priority_reason="A release waits for the interface choice."),
                self.card("settled", 3, applied, status="done", answer="Confirmed A"),
            ],
        }

    def render(self, state, markdown):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as directory:
            source = Path(directory) / "state.json"
            output = Path(directory) / ("page.md" if markdown else "page.html")
            source.write_text(json.dumps(state), encoding="utf-8")
            command = [sys.executable, "-B", str(SCRIPT), "render", str(source), "-o", str(output)]
            if markdown:
                command.append("--md")
            result = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(json.loads(source.read_text(encoding="utf-8")), state)
            return result, output.read_text(encoding="utf-8") if result.returncode == 0 else ""

    def open_cards(self, state, markdown):
        result, content = self.render(state, markdown)
        self.assertEqual(result.returncode, 0, result.stderr)
        if markdown:
            first = content.split("## Needs you\n", 1)[1].split("## After that", 1)[0].split("</section>", 1)[0]
            parts = re.split(r"(?m)^(#{3,4} .*)$", first)[1:]
            order, cards = [], {}
            for heading, body in zip(parts[::2], parts[1::2]):
                match = re.fullmatch(r"#{3,4} (\d+)\. .*", heading)
                order.append(match[1] if match else heading.lstrip("# "))
                if match:
                    cards[match[1]] = body
        else:
            first = content.split('<section><h2>Needs you</h2>', 1)[1].split('</section>', 1)[0]
            order = re.findall(r'<h3 data-num="\d+">([^<]*)</h3>|<details open class="step" data-step="[^"]+" data-num="(\d+)"', first)
            order = [heading or num for heading, num in order]
            cards = {num: body for num, body in re.findall(r'data-num="(\d+)"><summary>(.*?)</details>', first, re.S)}
        now = re.search(r"Now: (.*)" if markdown else r"<strong>Now:</strong> ([^<]*)", content)[1]
        return order, cards, now, first

    def test_waiting_cards_lead_with_their_own_label_and_count(self):
        state = self.state()
        for markdown in (False, True):
            with self.subTest(markdown=markdown):
                order, cards, now, first = self.open_cards(state, markdown)
                self.assertEqual(order, ["4"])
                self.assertEqual(now, "1 decision waiting for your ruling; Continue independent work.")
                self.assertIn("Waiting for your ruling", cards["4"])
                self.assertNotIn("Optional review", cards["4"])
                self.assertNotIn("ruled option to confirm", cards["4"])
                self.assertNotIn('aria-pressed="true"', first)
                self.assertNotIn("Picked:", first)

        two = self.state()
        two["steps"].append(self.card("second", 7, two["steps"][0]["ruling"], waiting=True))
        two["groups"] = [{"title": "Interface run", "steps": ["review", "held"]}]
        two["steps"].append({"id": "run", "num": 1, "kind": "command", "status": "open", "priority": "medium", "title": "Run a command",
                             "where": "Local shell", "why": "Produce output", "success": "Output exists",
                             "command": "echo output"})
        for markdown in (False, True):
            with self.subTest(markdown=markdown, waiting=2):
                order, cards, now, _ = self.open_cards(two, markdown)
                self.assertEqual(order, ["Interface run", "4", "Other steps", "7", "1"])
                self.assertEqual(now, "2 decisions waiting for your ruling; Continue independent work.")

        settled = copy.deepcopy(two)
        settled["now"] = "2 decisions waiting for your ruling; Continue independent work."
        for step in settled["steps"]:
            if step.get("waiting"):
                step.update(status="done", answer="Chosen B")
        absent = copy.deepcopy(state)
        absent["steps"][0].pop("waiting")
        absent["now"] = "1 decision waiting for your ruling; Continue independent work."
        for markdown in (False, True):
            with self.subTest(markdown=markdown, waiting=0):
                order, _, now, _ = self.open_cards(settled, markdown)
                self.assertEqual(order, ["1"])
                self.assertEqual(now, "Continue independent work.")
                content = self.render(settled, markdown)[1]
                self.assertRegex(content, r"Why high:(?:</strong>)? A release waits for the interface choice\.")
                self.assertNotIn("Waiting for your ruling", content)
                done = content.split("## Done so far" if markdown else '<div id="done-steps">', 1)[1]
                for value in ("Chosen B", "Not applied", "PICK F: B", "REASON F: Clearer names"):
                    self.assertIn(value, done)
                order, cards, now, _ = self.open_cards(absent, markdown)
                self.assertEqual(order, ["4"])
                self.assertEqual(now, absent["now"])
                self.assertNotIn("Waiting for your ruling", cards["4"])
                self.assertNotIn("Optional review", cards["4"])

        for value, kind in (("yes", "decision"), (True, "command")):
            bad = copy.deepcopy(two)
            target = next(step for step in bad["steps"] if step["kind"] == kind)
            target["waiting"] = value
            result, _ = self.render(bad, False)
            self.assertEqual(result.returncode, 2)
            self.assertIn("waiting must be a boolean on a decision: " + target["id"], result.stderr)


class ReadResponsesTest(unittest.TestCase):
    def test_read_matches_exported_filenames_to_tilde_ids(self):
        state = {
            "title": "Decision tracker", "goal": "Read decisions", "now": "Review picks",
            "updated": "2026-11-15", "after": [], "sessions": [], "done": [], "side_notes": [],
            "steps": [
                {"id": sid, "num": num, "kind": "decision", "status": "open", "priority": "medium", "scope": "single",
                 "title": "Choose a path", "recommendation": "Use B",
                 "options": [{"id": "B", "label": "Second path"},
                             {"id": "C", "label": "Third path"}]}
                for num, sid in [(71, "census-2qt.93.7~Q"), (72, "census-co0.38.14~Q"),
                                 (73, "census-ohe.8~Q"), (74, "ordinary")]
            ],
        }
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as directory:
            source = Path(directory) / "state.json"
            source.write_text(json.dumps(state), encoding="utf-8")
            db = Path(directory) / "db"
            picks = db / "picks"
            picks.mkdir(parents=True)
            for filename, option in [("census-2qt.93.7@Q.json", "B"),
                                     ("census-co0.38.14@Q.json", "B"),
                                     ("census-ohe.8@Q.json", "C"), ("ordinary.json", "B")]:
                (picks / filename).write_text(json.dumps({"option": option}), encoding="utf-8")
            result = subprocess.run(
                [sys.executable, "-B", str(SCRIPT), "read", str(source), str(db)],
                capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "71. census-2qt.93.7~Q: pick B\n"
                             "72. census-co0.38.14~Q: pick B\n"
                             "73. census-ohe.8~Q: pick C\n"
                             "74. ordinary: pick B\n")


class ReadbackGateCLI(unittest.TestCase):
    def setUp(self):
        scratch = SCRIPT.parents[4] / "_worktrees"
        scratch.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)
        self.source = self.work / "state.json"
        self.output = self.work / "page.html"
        self.record = self.source.with_suffix(".readback.json")
        self.db = self.work / "db"
        self.db.mkdir()
        self.state = dict(title="Host setup", goal="Configure the host.", now="Choose a host.",
                          updated="2026-12-08", url="https://example.com/tracker", after=[], sessions=[],
                          done=[], side_notes=[], steps=[
            dict(id="configure", num=1, kind="command", status="open", priority="medium",
                 title="Configure the host", where="Host shell", why="Write the settings.",
                 success="The settings exist.", command="echo configure"),
            dict(id="host", num=2, kind="decision", status="open", priority="medium", scope="single",
                 title="Choose a host", recommendation="Use the local host.",
                 direct=dict(reason="intent", text="Only you can choose your preferred host."),
                 options=[dict(id="A", label="Local host"), dict(id="B", label="Server")])])

    def cli(self, action, *args):
        self.source.write_text(json.dumps(self.state))
        return subprocess.run([sys.executable, "-B", str(SCRIPT), action, str(self.source), *map(str, args)],
                              capture_output=True, text=True)

    def render(self, code):
        self.output.write_text("Previous page")
        result = self.cli("render", "-o", self.output)
        self.assertEqual(result.returncode, code, result.stderr)
        if code:
            self.assertEqual(self.output.read_text(), "Previous page")
            self.assertFalse(self.source.with_suffix(".render.json").exists())
            self.assertFalse(self.source.with_suffix(".numbers.json").exists())
        return result

    def read(self, collection=None, body=None):
        for name in ("ticks", "picks", "notes"):
            (self.db / name).mkdir(exist_ok=True)
        if collection:
            folder = self.db / collection
            folder.mkdir(exist_ok=True)
            (folder / "response.json").write_text(json.dumps(body))
        result = self.cli("read", self.db)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def test_published_tracker_requires_recent_readback_and_first_publish_is_exempt(self):
        self.assertIn("read", self.render(2).stderr)
        self.state.pop("url")
        self.render(0)
        self.state["url"] = "https://example.com/tracker"
        self.read()
        self.render(0)

    def test_stale_readback_requires_a_new_read(self):
        old = (datetime.now(timezone.utc) - timedelta(minutes=16)).isoformat()
        record = dict(read_at=dict.fromkeys(("ticks", "picks", "notes"), old), responses=[])
        self.record.write_text(json.dumps(record))
        self.assertIn("read again", self.render(2).stderr)
        self.read()
        self.render(0)

    def test_ticks_only_read_cannot_cover_a_waiting_pick(self):
        (self.db / "picks").mkdir()
        (self.db / "picks" / "host.json").write_text(json.dumps(dict(option="A", at="2026-12-08T05:00:00Z")))
        export = self.work / "ticks-only"
        (export / "ticks").mkdir(parents=True)
        ticks = self.work / "ticks.jsonl"
        ticks.write_text("")
        for source in (export, ticks):
            with self.subTest(source=source.name):
                result = self.cli("read", source)
                self.assertEqual(result.returncode, 0, result.stderr)
                message = self.render(2).stderr
                self.assertIn("picks", message)
                self.assertIn("notes", message)
        self.read()
        self.assertIn("host: apply pick A", self.render(2).stderr)
        self.state["steps"][1].update(status="done", answer="Use the local host.")
        self.render(0)

    def test_reading_ticks_does_not_refresh_other_collections(self):
        self.read()
        record = json.loads(self.record.read_text()) if self.record.exists() else dict(responses=[])
        old = (datetime.now(timezone.utc) - timedelta(minutes=16)).isoformat()
        record["read_at"] = dict.fromkeys(("ticks", "picks", "notes"), datetime.now(timezone.utc).isoformat())
        record["read_at"]["picks"] = old
        self.record.write_text(json.dumps(record))
        ticks = self.work / "ticks.jsonl"
        ticks.write_text("")
        result = self.cli("read", ticks)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("picks", self.render(2).stderr)
        self.assertEqual(json.loads(self.record.read_text())["read_at"]["picks"], old)
        self.read()
        self.render(0)

    def test_pick_must_be_settled_or_acknowledged_with_its_timestamp(self):
        self.state["steps"][1]["id"] = "response"
        pick = dict(option="A", at="2026-12-08T05:00:00Z")
        self.read("picks", pick)
        self.assertIn("response", self.render(2).stderr)
        self.state["steps"][1]["seen_pick"] = dict(pick, at="2026-12-07T05:00:00Z")
        self.render(2)
        self.state["steps"][1]["seen_pick"] = pick
        self.render(0)
        result = self.cli("render", "-o", self.output, "--responses", self.db)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.state["steps"][1].update(answer="Use the local host.")
        self.assertIn("mark it done", self.cli("render", "-o", self.output).stderr)
        self.state["steps"][1].update(status="done", answer="Use the local host.\nThe server can wait.")
        self.assertIn("needs a one-line answer", self.cli("render", "-o", self.output).stderr)
        self.state["steps"][1]["answer"] = "Use the local host."
        self.state["steps"][1].pop("seen_pick")
        self.render(0)
        self.assertIn("<p>Use the local host.</p>", self.output.read_text())

    def test_matching_tick_blocks_until_command_is_done(self):
        self.state["steps"][0]["id"] = "response"
        tick = dict(done=True, cmd="old command", at="2026-12-08T05:00:00Z")
        self.read("ticks", tick)
        self.render(0)
        for suffix in (".render.json", ".numbers.json"):
            self.source.with_suffix(suffix).unlink()
        tick["cmd"] = hashlib.sha256(b"echo configure").hexdigest()
        self.read("ticks", tick)
        self.assertIn("response", self.render(2).stderr)
        self.state["steps"][0].update(status="done", result="Settings saved.")
        self.render(0)

    def test_unanswered_note_blocks_even_on_a_finished_card(self):
        self.state["steps"][1].update(status="done", answer="Use the local host.")
        self.read("notes", dict(step="host", text="Does it work offline?", at="2026-12-08T05:00:00Z"))
        self.assertIn("response", self.render(2).stderr)
        self.state["steps"][1]["replies"] = dict(response="Yes, it works offline.")
        self.render(0)

    def test_note_on_removed_step_names_a_possible_recovery(self):
        self.read("notes", dict(step="host", text="Does it work offline?", at="2026-12-08T05:00:00Z"))
        step = self.state["steps"].pop()
        message = self.render(2).stderr
        self.assertIn("restore the step or delete the note", message)
        self.assertIn("unfiltered", message)
        self.assertIn("--replace", message)
        self.assertIn("fresh DBDIR", message)
        (self.db / "notes" / "response.json").unlink()
        notes = self.work / "notes.jsonl"
        notes.write_text("")
        result = self.cli("read", notes)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.render(2)
        result = self.cli("read", notes, "--replace")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.render(0)
        for suffix in (".render.json", ".numbers.json"):
            self.source.with_suffix(suffix).unlink()
        self.read("notes", dict(step="host", text="Does it work offline?", at="2026-12-08T05:00:00Z"))
        self.state["steps"].append(dict(step, replies=dict(response="Yes.")))
        self.render(0)

    def test_missing_empty_collection_explains_directory_and_json_lines_recovery(self):
        for name in ("ticks", "picks"):
            (self.db / name).mkdir()
        for recovery in ("directory", "json-lines"):
            with self.subTest(recovery=recovery):
                for _ in range(2):
                    result = self.cli("read", self.db)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    message = self.render(2).stderr
                    self.assertIn("notes not read", message)
                    self.assertIn("DBDIR/notes", message)
                    self.assertIn("empty", message)
                    self.assertIn("notes.jsonl", message)
                if recovery == "directory":
                    (self.db / "notes").mkdir()
                    result = self.cli("read", self.db)
                else:
                    notes = self.work / "notes.jsonl"
                    notes.write_text("")
                    result = self.cli("read", notes)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.render(0)
                for suffix in (".render.json", ".numbers.json", ".readback.json"):
                    self.source.with_suffix(suffix).unlink()
                if recovery == "directory":
                    (self.db / "notes").rmdir()

    def test_replace_read_clears_a_deleted_tick_for_a_rerun(self):
        tick = dict(done=True, cmd=hashlib.sha256(b"echo configure").hexdigest(), at="2026-12-08T05:00:00Z")
        for directory in (False, True):
            with self.subTest(directory=directory):
                files = []
                for name in ("ticks", "picks", "notes"):
                    path = self.work / (name + ".jsonl")
                    path.write_text(json.dumps(dict(id="configure", data=tick)) + "\n" if name == "ticks" else "")
                    files.append(path)
                result = self.cli("read", *files)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("mark the command done", self.render(2).stderr)
                files[0].write_text("")
                result = self.cli("read", files[0])
                self.assertEqual(result.returncode, 0, result.stderr)
                self.render(2)
                if directory:
                    self.read()
                else:
                    result = self.cli("read", files[0], "--replace")
                    self.assertEqual(result.returncode, 0, result.stderr)
                self.render(0)
                for suffix in (".render.json", ".numbers.json"):
                    self.source.with_suffix(suffix).unlink()

    def test_json_lines_merge_collections_and_keep_unapplied_responses(self):
        stamp = "2026-12-08T05:00:00Z"
        docs = dict(picks=dict(id="host", data=dict(option="A", at=stamp), updatedAt=stamp),
                    ticks=dict(id="configure", data=dict(done=True, cmd=hashlib.sha256(b"echo configure").hexdigest(),
                                                        at=stamp), updatedAt=stamp),
                    notes=dict(id="question", data=dict(step="host", text="Offline?", at=stamp), updatedAt=stamp))
        files = []
        for name, doc in docs.items():
            path = self.work / (name + ".jsonl")
            path.write_text(json.dumps(doc) + "\n")
            files.append(path)
        before = datetime.now(timezone.utc)
        result = self.cli("read", *files)
        self.assertEqual(result.returncode, 0, result.stderr)
        record = json.loads(self.record.read_text())
        for name in docs:
            self.assertGreaterEqual(datetime.fromisoformat(record["read_at"][name].replace("Z", "+00:00")), before)
        self.assertEqual(record["responses"], [dict(doc["data"], collection=name, id=doc["id"], updatedAt=stamp)
                                               for name, doc in sorted(docs.items(), key=lambda item:
                                                   ("ticks", "picks", "notes").index(item[0]))])
        self.assertIn("host: pick A", result.stdout)
        self.assertIn("configure: ticked", result.stdout)
        self.assertIn("Unanswered note question: Offline?", result.stdout)
        message = self.render(2).stderr
        for item in ("host", "configure", "question"):
            self.assertIn(item, message)
        empty = self.work / "query.jsonl"
        changed = dict(id="host", data=dict(option="B", at="2026-12-08T06:00:00Z"), updatedAt=stamp)
        empty.write_text(json.dumps(changed) + "\n")
        result = self.cli("read", empty, "--collection", "picks")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("host: pick B", result.stdout)
        empty.write_text("")
        result = self.cli("read", empty, "--collection", "picks")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.render(2)
        self.state["steps"][0].update(status="done", result="Settings saved.")
        self.state["steps"][1].update(status="done", answer="Use the local host.", replies=dict(question="Yes."))
        self.render(0)
        self.assertEqual(len(json.loads(self.record.read_text())["responses"]), 3)


class CommandPointerCLI(unittest.TestCase):
    def setUp(self):
        scratch = SCRIPT.resolve().parents[4] / "_worktrees/tmp"
        scratch.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)
        self.source = self.work / "state.json"
        self.output = self.work / "page.md"
        self.body = self.work / "body.md"
        self.body.write_text("Fix the bug.\n", encoding="utf-8")
        self.step = dict(id="push", num=1, kind="command", status="open", priority="medium", title="Push the fix",
                         where="Local shell", why="Publish the fix", success="The branch exists",
                         command="echo ready", previews=[dict(title="PR body", path=str(self.body))])
        self.state = dict(title="Release tracker", goal="Finish release", now="Push the fix",
                          updated="2026-12-02", steps=[self.step], after=[], sessions=[], done=[], side_notes=[])
        self.env = dict(os.environ)
        binary = self.work / "bin"
        binary.mkdir()
        gh = binary / "gh"
        gh.write_text("#!/usr/bin/env python3\nimport json, os, sys\nfrom pathlib import Path\n"
                      "data=json.loads(Path(os.environ['POINTER_FIXTURE']).read_text())\n"
                      "endpoint=sys.argv[2]\n"
                      "if endpoint.rsplit('/', 1)[-1].isdigit():\n"
                      "    collection = 'issues' if '/issues/' in endpoint else 'pulls'\n"
                      "    row = next((row for row in data.get(collection, []) if row['number'] == int(endpoint.rsplit('/', 1)[-1])), None)\n"
                      "    if row is None: sys.stderr.write('(HTTP 404)'); sys.exit(1)\n"
                      "    print(json.dumps(row)); sys.exit()\n"
                      "with open(os.environ['POINTER_FIXTURE']+'.calls', 'a') as log: log.write(endpoint+'\\n')\n"
                      "rows=data['files'] if '/files?' in endpoint else [row for row in data['pulls'] if row['state'] == ('closed' if 'state=closed' in endpoint else 'open')]\n"
                      "print(json.dumps([rows] if '--paginate' in sys.argv else rows))\n")
        gh.chmod(0o755)
        self.env.update(PATH=str(binary) + os.pathsep + os.environ["PATH"],
                        POINTER_FIXTURE=str(self.work / "pulls.json"))
        self.set_pulls([])

    def cli(self, action, *args, code=0):
        self.source.write_text(json.dumps(self.state))
        result = subprocess.run([sys.executable, "-B", str(SCRIPT), action, str(self.source), *map(str, args)],
                                cwd=self.work, env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result

    def render(self, code=0, md=True):
        return self.cli("render", "-o", self.output, *(["--md"] if md else []), code=code)

    def git(self, *args):
        result = subprocess.run(["git", "-C", str(self.work), *args], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def live_branch(self):
        self.git("init", "-b", "fix/demo")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "--allow-empty", "-m", "base")
        self.git("init", "--bare", str(self.work / "remote.git"))
        self.git("remote", "add", "origin", str(self.work / "remote.git"))
        self.step["command"] = "git push -u origin fix/demo"
        self.step["why"] = "Publish fix/demo, local only in " + str(self.work)
        self.step["live"] = dict(checkout=str(self.work), remote="origin", branch="fix/demo",
                                 repo="example/project", head="contributor:fix/demo", files=["fix.py"], remote_sha=None,
                                 base=self.git("rev-parse", "HEAD"))

    def set_pulls(self, pulls, files=None):
        (self.work / "pulls.json").write_text(json.dumps(dict(pulls=pulls, files=files or [])))

    def live_stack(self):
        self.live_branch()
        self.git("remote", "rename", "origin", "upstream")
        base = self.git("rev-parse", "HEAD")
        for branch in ("fix/demo", "fix/middle", "fix/top"):
            if branch != "fix/demo":
                self.git("branch", branch)
            self.git("push", "upstream", branch)
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "--allow-empty", "-m", "fix")
        for branch in ("fix/middle", "fix/top"):
            self.git("branch", "-f", branch, "HEAD")
        shared = self.step["live"]
        shared.pop("branch")
        shared.pop("head")
        shared.pop("remote_sha")
        shared.update(remote="upstream", branches=[dict(branch=branch, head="contributor:" + branch,
                      remote_sha=base) for branch in ("fix/demo", "fix/middle", "fix/top")])
        self.step.update(command="gh stack push --remote upstream",
                         why="Publish fix/demo, fix/middle, and fix/top, local only in " + str(self.work))

    def test_render_and_pointer_accept_a_three_branch_stack_push(self):
        self.live_stack()
        self.render()
        self.assertIn("gh stack push --remote upstream", self.output.read_text())
        self.cli("pointer", "push")
        self.step["command"] = "gh stack push --remote origin"
        self.render()
        self.assertIn("push command differs", self.cli("pointer", "push", code=2).stderr)
        self.step["why"] = "Publish fix/demo and fix/middle, local only in " + str(self.work)
        self.assertIn("fix/top", self.render(code=2).stderr)
        self.step["why"] += "; also fix/top"
        self.render(md=False)

    def test_stack_pointer_rechecks_each_branch(self):
        self.live_stack()
        self.render()
        head = self.git("rev-parse", "HEAD")
        base = self.step["live"]["base"]
        for index, branch in enumerate(("fix/middle", "fix/top"), 1):
            with self.subTest(branch=branch, change="local"):
                self.git("branch", "-f", branch, base)
                self.assertIn("local branch moved", self.cli("pointer", "push", code=2).stderr)
                self.git("branch", "-f", branch, head)
            with self.subTest(branch=branch, change="remote"):
                self.git("push", "upstream", branch)
                self.assertIn("remote branch moved", self.cli("pointer", "push", code=2).stderr)
                self.step["live"]["branches"][index]["remote_sha"] = head
                self.render()
                self.cli("pointer", "push")
                self.git("--git-dir", str(self.work / "remote.git"), "update-ref", "refs/heads/" + branch, base)
                self.step["live"]["branches"][index]["remote_sha"] = base
                self.render()

    def test_stack_pointer_drops_push_only_when_all_branches_are_current(self):
        self.live_stack()
        head = self.git("rev-parse", "HEAD")
        self.git("push", "upstream", "fix/demo")
        self.step["live"]["branches"][0]["remote_sha"] = head
        self.render()
        self.cli("pointer", "push")
        self.git("push", "upstream", "fix/middle", "fix/top")
        for target in self.step["live"]["branches"]:
            target["remote_sha"] = head
        remote = self.work / "remote.git"
        unavailable = remote.rename(self.work / "remote-unavailable.git")
        try:
            self.assertIn("cannot check live state", self.render().stderr)
        finally:
            unavailable.rename(remote)
        self.assertIn("already at local SHA", self.cli("pointer", "push", code=2).stderr)
        self.assertIn("mark it done", self.render(code=2).stderr)
        self.assertIn("Pushed fix/demo", self.cli("check-open", code=2).stderr)
        self.step.update(status="done", result="Pushed all three branches.")
        self.render()
        self.assertIn("Pushed all three branches.", self.output.read_text().split("## Done so far")[1])

    def test_merge_and_close_require_the_named_target_to_be_finished(self):
        self.state["repo"] = "example/project"
        pulls = [dict(number=42, state="closed", merged_at=None)]
        issues = [dict(number=43, state="open")]
        fixture = self.work / "pulls.json"
        for kind, action, number, rows, field, value, result in (
                ("pr", "merge", 42, pulls, "merged_at", "2026-12-19T09:00:00Z", "Merged #42."),
                ("issue", "close", 43, issues, "state", "closed", "Closed #43.")):
            with self.subTest(action=action):
                command = "gh %s %s %d -R example/project" % (kind, action, number)
                if kind == "pr":
                    command = ("gh pr checks 42 -R example/project --watch --fail-fast &&\n"
                               "gh pr review 42 -R example/project --approve &&\n" + command)
                self.step.update(status="open", why="Finish #%d" % number, command=command)
                self.step.pop("result", None)
                fixture.write_text(json.dumps(dict(pulls=pulls, issues=issues)))
                self.render()
                rows[0][field] = value
                fixture.write_text(json.dumps(dict(pulls=pulls, issues=issues)))
                self.assertIn("mark it done", self.render(code=2).stderr)
                self.step.update(command=command + " && echo still pending")
                self.render()
                self.step.update(status="done", command=command, result=result)
                self.render()
                self.assertIn("Done so far", self.output.read_text())
                self.assertIn(result.split()[0], self.output.read_text().split("## Done so far")[1])

    def test_unreadable_live_step_stays_open(self):
        self.step.update(command="gh issue close 43 -R example/project", why="Resolve example/project#43")
        (self.work / "pulls.json").unlink()
        self.assertIn("cannot check live state", self.render().stderr)
        self.assertIn("gh issue close 43", self.output.read_text().split("## Done so far")[0])

    def test_pushed_branch_with_pr_creation_still_pending(self):
        self.live_branch()
        self.step["command"] = ("cd " + str(self.work) + " &&\n" + self.step["command"] +
                                " &&\ngh pr create -R example/project -H contributor:fix/demo -F body.md")
        self.render()
        self.git("push", "origin", "fix/demo")
        self.assertIn("remove the push", self.render(code=2).stderr)
        self.set_pulls([dict(number=42, state="closed", merged_at="2099-12-02T00:00:00Z",
                             updated_at="2099-12-02T00:00:00Z",
                             html_url="https://github.com/example/project/pull/42",
                             head=dict(label="contributor:fix/demo", sha=self.git("rev-parse", "HEAD")))])
        self.git("push", "origin", "--delete", "fix/demo")
        self.assertIn("mark it done", self.render(code=2).stderr)
        self.step.update(status="done", result="Merged https://github.com/example/project/pull/42.")
        self.render()
        self.assertIn("Merged [https://github.com/example/project/pull/42]", self.output.read_text().split("## Done so far")[1])

    def test_render_accepts_a_bare_head_for_a_same_repository_pr(self):
        self.live_branch()
        self.step["live"]["head"] = "example:fix/demo"
        self.step["command"] = ("cd " + str(self.work) + " &&\n" + self.step["command"] +
                                " &&\ngh pr create -R example/project -H fix/demo -F body.md")
        self.render()

    def test_render_names_the_step_when_the_pr_head_differs(self):
        self.live_branch()
        self.step["command"] = ("cd " + str(self.work) + " &&\n" + self.step["command"] +
                                " &&\ngh pr create -R example/project -H fix/demo -F body.md")
        self.assertIn("step 1 (push): PR creation differs", self.render(code=2).stderr)

    def test_render_and_pointer_accept_branchless_body_edits(self):
        self.live_branch()
        self.state["repo"] = "example/project"
        self.step["live"] = dict(repo="example/project", prs=[41, 42, 43, 44], issues=[1750])
        self.step["command"] = " &&\n".join("gh pr edit %d -R example/project -F %s" % (number, self.body)
                                          for number in (41, 42, 43, 44))
        self.step["command"] += " &&\ngh issue comment 1750 -R example/project -F " + str(self.body)
        self.step["why"] = "Update #41, #42, #43, #44, and #1750."
        fixture = dict(pulls=[dict(number=number, state="open", merged_at=None,
                                  html_url="https://github.com/example/project/pull/" + str(number))
                              for number in (41, 42, 43, 44)],
                       issues=[dict(number=1750, state="open", title="Release",
                                    html_url="https://github.com/example/project/issues/1750")])
        (self.work / "pulls.json").write_text(json.dumps(fixture))
        self.render()
        self.assertIn("gh issue comment 1750", self.output.read_text())
        self.cli("pointer", "push")
        self.step["live"]["prs"] = [41, 42, 43]
        self.assertIn("body command differs", self.render(code=2).stderr)
        self.step["live"]["prs"] = [41, 42, 43, 44]
        fixture["issues"] = []
        (self.work / "pulls.json").write_text(json.dumps(fixture))
        self.assertIn("no longer exists", self.cli("pointer", "push", code=2).stderr)
        self.render(md=False)

    def test_render_refuses_open_commands_without_replacing_page(self):
        for md in (True, False):
            self.step["command"] = "echo ready"
            self.render(md=md)
            previous = self.output.read_bytes()
            for command in ('echo "$PWD/pr-body.md"', 'open_pr() { gh pr create; }', 'nohup make', 'cat /work/body | gh pr create -F -'):
                self.step["command"] = command
                self.render(code=2, md=md)
                self.assertEqual(self.output.read_bytes(), previous)
            self.step.update(status="done", result="Already run")
            self.render(md=md)
            self.step.update(status="open")

    def test_render_requires_matching_target_references_in_why(self):
        self.git("init", "-b", "fix/demo")
        self.git("remote", "add", "origin", "git@github.com:example/project.git")
        cases = [
            ("git push -u origin fix/demo", "fix/demo"),
            ("git -C /work/repo push --delete origin fix/demo", "fix/demo"),
            ("git push -o ci.skip origin fix/demo", "fix/demo"),
            ("gh pr create -R example/project --head contributor:fix/demo -F /work/body.md", "fix/demo"),
            ("gh pr create -R example/project --head=contributor:fix/demo -F /work/body.md", "fix/demo"),
            ("gh pr create -R example/project -H contributor:fix/demo -F /work/body.md", "fix/demo"),
            ("gh pr merge 42 -R example/project --merge", "42"),
            ("gh pr checks -R example/project 42 --watch", "42"),
            ("echo ready && gh pr review 42 -R example/project --approve", "42"),
        ]
        for md in (True, False):
            self.step.update(command="echo ready", why="Produce output")
            self.render(md=md)
            previous = self.output.read_bytes()
            for command, target in cases:
                with self.subTest(command=command, md=md):
                    self.step.update(command=command.replace("/work/body.md", str(self.body)).replace("/work/repo", str(self.work)), why="Publish the fix; see https://github.com/example/project")
                    result = self.render(code=2, md=md)
                    self.assertIn(target, result.stderr)
                    self.assertIn("why", result.stderr)
                    self.assertEqual(self.output.read_bytes(), previous)

    def test_render_accepts_matching_links_and_local_only_branches(self):
        self.git("init", "-b", "fix/demo")
        self.git("remote", "add", "origin", "git@github.com:example/project.git")
        self.state["repo"] = "example/project"
        branch = "[fix/demo](https://github.com/contributor/project/tree/fix/demo)"
        local = "fix/demo is local only in /work/repo"
        cases = [
            ("git push -u origin fix/demo", "Publish " + branch),
            ("git push origin v1.2.0", "Publish https://github.com/example/project/releases/tag/v1.2.0"),
            ("git push -u origin fix/demo", "Local only in /work/repo: publish fix/demo."),
            ("git push -u origin fix/demo", "Pushes the local branch fix/demo (worktree /work/repo; not on GitHub yet)"),
            ("git -C /work/repo push -o ci.skip origin fix/demo", "Publish " + branch),
            ("git push --force-with-lease=refs/heads/fix/demo:abc origin fix/demo", "Publish " + local),
            ("git push origin fix/demo &&\ngh pr create -R example/project -H contributor:fix/demo -F /work/body.md",
             "Publish " + local + ", then open a pull request from it"),
            ("gh pr create -R example/project --head contributor:fix/demo -F /work/body.md", "Open a PR from " + branch),
            ("gh pr merge 42 -R example/project --merge", "Merge #42"),
            ("gh pr checks 42 -R example/project", "Check example/project#42"),
            ("gh pr review 42 -R example/project --approve", "Approve https://github.com/example/project/pull/42"),
            ("gh pr merge 42 -R example/project", "Merge the fix (https://github.com/example/project/pull/42)"),
            ("gh pr merge 42 -R example/project", "Merge https://github.com/example/project/pull/42: CI is green"),
            ("gh pr view 42 -R example/project", "Read [the change](https://github.com/example/project/pull/42)"),
            ("gh pr create -R example/project -F /work/body.md", "Open a pull request"),
            ("git cherry-pick abc123", "Apply the commit"),
            ("gh pr list --limit 42", "List pull requests"),
            ("printf 'git push origin fix/demo'", "Show an example"),
            ("my-push origin fix/demo", "Publish the fix"),
        ]
        for md in (True, False):
            for command, why in cases:
                with self.subTest(command=command, md=md):
                    self.step.update(command=command.replace("/work/body.md", str(self.body)).replace("/work/repo", str(self.work)), why=why)
                    self.render(md=md)

    def test_render_does_not_match_other_targets_or_other_step_fields(self):
        self.state["repo"] = "example/project"
        for command, why in [
            ("gh pr merge 42 -R example/project", "Merge #420"),
            ("gh pr merge 42 -R example/project", "Merge other/project#42"),
            ("gh pr merge 42 -R example/project", "Merge https://github.com/other/project/pull/42"),
            ("git push origin fix/demo", "Publish https://github.com/example/project/tree/fix/demo-other"),
            ("git push origin fix/demo", "fix/other is local only in /work/repo"),
            ("git push origin fix/demo", "fix/demo.other is local only in /work/repo"),
            ("git push origin fix/demo", "fix/demo is local only"),
            ("git push origin fix/demo", "fix/demo has a draft at /work/body.md"),
            ("gh pr create --head contributor:fix/demo -F /work/body.md",
             "Publish https://github.com/other/project/tree/fix/demo"),
        ]:
            with self.subTest(command=command, why=why):
                self.step.update(command=command.replace("/work/body.md", str(self.body)), why=why,
                                 success="See https://github.com/example/project/pull/42")
                self.render(code=2)
        self.step.update(command="git push origin fix/demo", why="Published", status="done", result="Already run")
        self.render()

    def test_pointer_keeps_repository_for_bare_pr_references(self):
        self.live_branch()
        self.git("push", "origin", "fix/demo")
        sha = self.git("rev-parse", "HEAD")
        self.state["repo"] = "example/project"
        self.step["command"] = "gh pr edit 42 -R example/project -F " + str(self.body)
        self.step["why"] = "Update #42"
        self.step["live"].update(remote_sha=sha, pr=42)
        self.set_pulls([dict(number=42, state="open", merged_at=None, updated_at="2099-12-02T00:00:00Z",
                             html_url="https://github.com/example/project/pull/42",
                             head=dict(label="contributor:fix/demo", sha=sha))])
        self.render()
        self.cli("pointer", "push")

    def test_render_reports_command_format_before_missing_targets(self):
        self.git("init", "-b", "fix/demo")
        self.git("remote", "add", "origin", "git@github.com:example/project.git")
        self.step["command"] = "git push origin fix/demo\ngh pr create -R example/project"
        self.assertIn("joined-paste", self.render(code=2).stderr)

    def test_pointer_accepts_a_semicolon_terminated_push(self):
        self.live_branch()
        self.step["command"] += ";"
        self.render()
        self.cli("pointer", "push")

    def test_pointer_rechecks_branch_after_commit(self):
        self.live_branch()
        self.render()
        self.cli("pointer", "push")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "--allow-empty", "-m", "move")
        self.assertIn("local branch moved", self.cli("pointer", "push", code=2).stderr)

    def test_pointer_binds_command_and_rendered_file(self):
        self.live_branch()
        self.render()
        self.step["command"] += " --dry-run"
        self.assertIn("differs from latest render", self.cli("pointer", "push", code=2).stderr)
        self.render()
        self.output.write_text("old page")
        self.assertIn("differs from latest render", self.cli("pointer", "push", code=2).stderr)

    def test_pointer_requires_the_live_remote_lease(self):
        self.live_branch()
        self.git("push", "origin", "fix/demo")
        previous = self.git("rev-parse", "HEAD")
        self.step["live"]["remote_sha"] = previous
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "--allow-empty", "-m", "fix")
        self.render()
        self.assertIn("explicit lease", self.cli("pointer", "push", code=2).stderr)
        self.step["command"] += " --force-with-lease=refs/heads/fix/demo:" + previous
        self.render()
        self.cli("pointer", "push")

    def test_pointer_detects_remote_action_already_done(self):
        self.live_branch()
        self.render()
        self.git("push", "origin", "fix/demo")
        self.assertIn("remote branch moved", self.cli("pointer", "push", code=2).stderr)

    def test_pointer_rejects_existing_and_overlapping_prs(self):
        self.live_branch()
        body = self.work / "body.md"
        body.write_text("Fix the bug.\n", encoding="utf-8")
        self.step.update(command="gh pr create -F " + str(body), previews=[dict(title="PR body", path=str(body))])
        self.render()
        for merged in (False, True):
            row = dict(number=42, state="closed" if merged else "open", merged_at="2099-12-02T00:00:00Z" if merged else None, updated_at="2099-12-02T00:00:00Z",
                       html_url="https://github.com/example/project/pull/42", head=dict(label="contributor:fix/demo", sha="a" * 40))
            self.set_pulls([row])
            self.assertIn("PR already", self.cli("pointer", "push", code=2).stderr)
            row["head"]["label"] = "someone:other-fix"
            self.set_pulls([row], [dict(filename="fix.py")])
            self.assertIn("same files", self.cli("pointer", "push", code=2).stderr)
            self.set_pulls([row], [dict(filename="unrelated.py")])
            self.cli("pointer", "push")

    def test_pointer_ignores_old_merges_and_binds_inspected_overlaps(self):
        self.live_branch()
        body = self.work / "body.md"
        body.write_text("Fix the bug.\n", encoding="utf-8")
        self.step.update(command="gh pr create -F " + str(body), previews=[dict(title="PR body", path=str(body))])
        row = dict(number=42, state="closed", merged_at="2000-01-01T00:00:00Z",
                   updated_at="2099-12-02T00:00:00Z", html_url="https://github.com/example/project/pull/42",
                   head=dict(label="someone:other-fix", sha="a" * 40))
        self.set_pulls([row], [dict(filename="fix.py")])
        self.render()
        self.cli("pointer", "push")
        row["merged_at"] = "2099-12-02T00:00:00Z"
        self.set_pulls([row], [dict(filename="fix.py")])
        self.assertIn("same files", self.cli("pointer", "push", code=2).stderr)
        self.step["live"]["checked_prs"] = {"42": "a" * 40}
        self.render()
        self.cli("pointer", "push")
        row["head"]["sha"] = "b" * 40
        self.set_pulls([row], [dict(filename="fix.py")])
        self.assertIn("same files", self.cli("pointer", "push", code=2).stderr)

    def test_push_only_pointer_does_not_fetch_pr_files(self):
        self.live_branch()
        row = dict(number=42, state="open", merged_at=None, updated_at="2099-12-02T00:00:00Z",
                   html_url="https://github.com/example/project/pull/42", head=dict(label="someone:other", sha="a" * 40))
        self.set_pulls([row], [dict(filename="fix.py")])
        self.render()
        self.cli("pointer", "push")
        calls = Path(self.env["POINTER_FIXTURE"] + ".calls").read_text()
        self.assertNotIn("/files?", calls)

    def test_html_pointer_needs_matching_publication(self):
        self.live_branch()
        self.state["url"] = "https://example.com/tracker"
        responses = self.work / "responses"
        responses.mkdir()
        for name in ("ticks", "picks", "notes"):
            (responses / name).mkdir()
        self.cli("read", responses)
        self.render(md=False)
        self.assertIn("publication", self.cli("pointer", "push", code=2).stderr)
        published = self.work / "published.html"
        published.write_bytes(self.output.read_bytes())
        self.cli("published", published)
        self.cli("pointer", "push")
        self.step["command"] += " --dry-run"
        self.render(md=False)
        self.assertIn("publication", self.cli("pointer", "push", code=2).stderr)


if __name__ == "__main__":
    unittest.main()
