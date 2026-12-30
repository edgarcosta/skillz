#!/usr/bin/env python3
"""Render a handback state, check open steps or a pointer, or read page responses.

Push/PR steps use live selectors: checkout (absolute), remote (configured name),
branch, repo (owner/name), head (owner:branch), files (repository-relative paths),
remote_sha (last observed SHA, or null if absent), base (branch-base commit SHA),
and optional pr (number). Optional checked_prs maps inspected, unrelated PR numbers
to their head SHAs; a new head requires inspection again.
For several branches, live.branches lists branch selector objects, inheriting
shared fields from live. Include every stack branch for gh stack push --remote X.
For body-only PR or issue edits without a branch, live.repo names the repository,
and live.prs and live.issues list positive numbers. Each command needs -R or --repo.
Render pins every local branch SHA and the exact step in <state stem>.render.json.
Pointer rechecks the local/remote branch and open/merged PRs, including other
branches touching the same files. Merged PRs before base are already incorporated.
Other overlaps require inspection before a new PR; push-only steps skip file lists.
After HTML publication, save url in state, read responses, render and publish, then download the
published page and pass it to `published STATE.json DOWNLOADED.html`.
Keep .render.json, .published.json, and the rendered file beside the state.

Exit codes: 0 success; 2 invalid arguments, invalid state, or input/output failure.
"""

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import html
import json
import os
import re
import runpy
import shlex
import sys
import tempfile
import unicodedata
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

try:
    from markdown_it import MarkdownIt
except ImportError:
    MarkdownIt = None


REPO = r"[A-Za-z0-9][A-Za-z0-9-]*/(?!\.{1,2}(?:#|$))[A-Za-z0-9_.][A-Za-z0-9_.-]*"
LINK = re.compile(
    r"(?<!`)(?P<ticks>`+)(?!`)(?P<code>[^\n]+?)(?P=ticks)(?!`)"
    r"|\[(?P<label>[^\]\n]*)\]\((?P<target>(?:[^\s<>()]|\([^\s<>()]*\))+)\)"
    r"|<(?P<autolink>https?://[^\s<>]+)>"
    r"|(?P<url>https?://[^\s<>\"'\x60]+)"
    r"|(?<![\w./#&=?%+-])(?:(?i:PR|pull[ \t]+request|issue)[ \t]+#?"
    r"|(?:(?P<repo>" + REPO + r"))?#)(?P<number>[0-9]+)(?![\w])")


class Usage(Exception):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(2, "handback-page: " + message + "\n")


def load(path):
    try:
        return json.loads(read_source(path))
    except ValueError as error:
        raise Usage("invalid JSON in %s: %s" % (path, error)) from error


def read_source(path):
    try:
        with Path(path).open(encoding="utf-8", newline="") as source:
            return source.read()
    except (OSError, UnicodeError) as error:
        raise Usage("cannot read %s: %s" % (path, error)) from error


def preview_html(path):
    source = read_source(path)
    if MarkdownIt is None:
        return '<pre>\n%s</pre>' % esc(source)
    return MarkdownIt("commonmark", {"html": False}).enable("table").render(source)


def command_hash(command):
    # Hash the exact text, whitespace included: any edit to a command must void its earlier tick.
    return hashlib.sha256(command.encode("utf-8")).hexdigest()


def prose(value, path="state"):
    if isinstance(value, str):
        for char in value:
            if ord(char) > 127 and unicodedata.category(char)[0] in "PSZC":
                raise Usage("non-ASCII punctuation or spacing in " + path)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            prose(item, "%s[%d]" % (path, index))
    elif isinstance(value, dict):
        for key, item in value.items():
            if key == "jury" and isinstance(item, dict):
                prose(item.get("agreement", ""), path + ".jury.agreement")
                for row in item["lines"]:
                    for field in ("juror", "model"):
                        prose(row[field], path + ".jury." + field)
            elif key == "appendix" and isinstance(item, list):
                for source in item:
                    prose(source["title"], path + ".appendix.title")
            elif key not in ("command", "notes", "question") and not (key == "label" and value.get("proposed") is True):
                prose(item, path + "." + key)


def source_value(line, prefix, label=None):
    label_pattern = re.escape(label) if label is not None else r"[^\s]+?"
    match = re.fullmatch(r"[ \t]*" + prefix + r"(?:[ \t]+(" + label_pattern + r"))?:([^\r\n]*)", line)
    if match:
        return match[1], match[2].strip()
    return source_value(line, prefix) if label is not None else None


def jury_label(step):
    return step["jury"].get("label", step["id"])


def doc_id(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_~:@+.-]{1,200}", value) is not None and value not in (".", "..")


def validate(state, render=False):
    if not isinstance(state, dict):
        raise Usage("state must be an object")
    for field in ("title", "goal", "now", "updated"):
        if not isinstance(state.get(field), str) or not state[field].strip():
            raise Usage("missing " + field)
    if not 2 <= len(state["title"].split()) <= 4:
        raise Usage("title must have two to four words")
    for field in ("steps", "after", "sessions", "done", "side_notes", "appendix", "groups"):
        if not isinstance(state.get(field, []), list) or (field not in state and field not in ("appendix", "groups")):
            raise Usage(field + " must be a list")
    if "repo" in state and (not isinstance(state["repo"], str) or not re.fullmatch(REPO, state["repo"])):
        raise Usage("repo must be owner/name")
    ids, numbers = set(), set()
    for item in state["steps"] + state["after"]:
        if not isinstance(item, dict):
            raise Usage("step must be an object")
        if item.get("id") is not None:
            sid = item["id"]
            if not doc_id(sid):
                raise Usage("step id must be a db document id")
            if sid in ids:
                raise Usage("duplicate step id: " + sid)
            ids.add(sid)
        num = item.get("num")
        if type(num) is not int or num < 1:
            raise Usage("step number must be a positive integer")
        if num in numbers:
            raise Usage("duplicate step number: %d" % num)
        numbers.add(num)
    for step in state["steps"]:
        sid = step.get("id")
        if sid is None:
            raise Usage("step id must be a db document id")
        if "priority" in step:
            priority = step["priority"]
            if type(priority) is int and priority > 0:
                step["priority"] = "high" if priority == 1 else "medium" if priority <= 3 else "low"
            elif not isinstance(priority, str) or priority not in ("high", "medium", "low"):
                raise Usage("step priority must be high, medium, or low: " + sid)
        if render and step.get("status") == "open":
            if "priority" not in step:
                raise Usage("open step missing priority: " + sid)
            reason = step.get("priority_reason")
            if step["priority"] == "high" and (not isinstance(reason, str) or not reason.strip() or
                                                reason.splitlines() != [reason]):
                raise Usage("high step needs a one-line priority_reason: " + sid)
        if step.get("kind") not in ("command", "decision") or step.get("status") not in ("open", "done"):
            raise Usage("invalid kind or status for " + sid)
        if not isinstance(step.get("title"), str) or not step["title"].strip():
            raise Usage("missing title for " + sid)
        if step["status"] == "done":
            field = "result" if step["kind"] == "command" else "answer"
            value = step.get(field)
            if not isinstance(value, str) or not value.strip():
                raise Usage("done %s %s missing %s" % (step["kind"], sid, field))
            if render and value.splitlines() != [value]:
                raise Usage("done %s %s needs a one-line %s" % (step["kind"], sid, field))
        if "waiting" in step and (type(step["waiting"]) is not bool or step["kind"] != "decision"):
            raise Usage("waiting must be a boolean on a decision: " + sid)
        if step["kind"] == "command":
            if "previews" in step:
                if not isinstance(step["previews"], list) or not step["previews"]:
                    raise Usage("command previews must be a nonempty list: " + sid)
                for preview in step["previews"]:
                    if not isinstance(preview, dict) or not isinstance(preview.get("title"), str) or not preview["title"].strip():
                        raise Usage("command preview needs a nonempty title: " + sid)
                    if not isinstance(preview.get("path"), str) or not Path(preview["path"]).is_absolute():
                        raise Usage("command preview needs an absolute path: " + sid)
            if step["status"] == "open":
                for field in ("where", "why", "success", "command"):
                    if not isinstance(step.get(field), str) or not step[field].strip():
                        raise Usage("open command %s missing %s" % (sid, field))
            continue
        if "context" in step and not isinstance(step["context"], str):
            raise Usage("decision context must be text: " + sid)
        for field in ("question", "ruling"):
            if field in step and not isinstance(step[field], str):
                raise Usage("decision %s must be text: %s" % (field, sid))
        if "built" in step and (not isinstance(step["built"], list) or
                               any(not isinstance(text, str) for text in step["built"])):
            raise Usage("decision built must be a list of text: " + sid)
        if "jury" in step and not step.get("options"):
            raise Usage("jury decision needs options: " + sid)
        if step["status"] == "open":
            if not isinstance(step.get("recommendation"), str) or not step["recommendation"].strip() or not step.get("options"):
                raise Usage("open decision needs a recommendation and options: " + sid)
        if "options" in step:
            if not isinstance(step["options"], list):
                raise Usage("decision options must be a list: " + sid)
            option_ids = set()
            for option in step["options"]:
                if not isinstance(option, dict) or not isinstance(option.get("id"), str) or not option["id"].strip():
                    raise Usage("decision option id must be a non-empty string: " + sid)
                if not isinstance(option.get("label"), str) or not option["label"].strip() or option["id"] in option_ids:
                    raise Usage("decision options need distinct ids and labels: " + sid)
                if "proposed" in option and type(option["proposed"]) is not bool:
                    raise Usage("option proposed must be a boolean: " + sid)
                option_ids.add(option["id"])
        if "jury" in step:
            jury = step["jury"]
            if not isinstance(jury, dict) or not isinstance(jury.get("lines"), list) or not jury["lines"]:
                raise Usage("jury lines must be a nonempty list: " + sid)
            label = jury_label(step)
            if label is not None and not doc_id(label):
                raise Usage("jury label must be a source label or null: " + sid)
            if "agreement" in jury and (not isinstance(jury["agreement"], str) or len(jury["agreement"].splitlines()) > 1):
                raise Usage("jury agreement must be one line: " + sid)
            jurors = set()
            for row in jury["lines"]:
                if not isinstance(row, dict):
                    raise Usage("juror must be an object: " + sid)
                for field in ("juror", "model"):
                    if not isinstance(row.get(field), str) or not row[field].strip():
                        raise Usage("juror needs nonempty " + field + ": " + sid)
                if row["juror"] in jurors:
                    raise Usage("duplicate juror: " + row["juror"])
                jurors.add(row["juror"])
                for field in ("pick", "reason"):
                    if field not in row:
                        continue
                    parsed = source_value(row[field], field.upper(), label) if isinstance(row[field], str) else None
                    if parsed is None:
                        raise Usage("invalid %s source line for %s: %s" % (field, row["juror"], sid))
                    if step["status"] == "open" and parsed[0] != label and (parsed[0] is not None or "label" in jury):
                        raise Usage("cross-labelled %s for %s: %s" % (field, row["juror"], sid))
                if "status" in row:
                    status = row["status"]
                    if not isinstance(status, str) or (status not in ("truncated", "no pick line; no reason line") and
                                                       not status.startswith("no reply, exit ")):
                        raise Usage("invalid jury status for " + row["juror"])
                    if status == "truncated" and ("pick" in row or "reason" in row):
                        raise Usage("truncated juror cannot hold evidence: " + row["juror"])
                if render and not any(field in row for field in ("pick", "reason", "status")):
                    raise Usage("jury decision %s is not converted yet" % sid)
        if render and step["status"] == "open":
            if "direct" in step:
                direct = step["direct"]
                if (not isinstance(direct, dict) or direct.get("reason") not in ("access", "intent", "action") or
                        not isinstance(direct.get("text"), str) or not direct["text"].strip()):
                    raise Usage("decision direct needs reason access, intent, or action and nonempty text: " + sid)
            elif "jury" not in step:
                raise Usage("open decision needs validated jury evidence or a direct reason: " + sid)
    for item in state.get("appendix", []):
        if not isinstance(item, dict) or not isinstance(item.get("title"), str) or not item["title"].strip() or not isinstance(item.get("text"), str):
            raise Usage("appendix items need a nonempty title and source text")
    step_ids = {step["id"] for step in state["steps"]}
    grouped = set()
    for group in state.get("groups", []):
        if not isinstance(group, dict) or not isinstance(group.get("title"), str) or not group["title"].strip():
            raise Usage("group needs a nonempty title")
        members = group.get("steps")
        if not isinstance(members, list) or not members:
            raise Usage("group steps must be a nonempty list")
        for sid in members:
            if not isinstance(sid, str) or sid not in step_ids or sid in grouped:
                raise Usage("missing or repeated group step: " + str(sid))
            grouped.add(sid)
    prose(state)


def validate_decision_scopes(state):
    for step in state["steps"]:
        if step["kind"] != "decision" or step["status"] != "open":
            continue
        sid = step["id"]
        if step.get("scope") not in ("single", "set"):
            raise Usage("decision scope must be single or set: " + sid)
        if step["scope"] == "set":
            items = step.get("items")
            if not isinstance(items, list) or not items:
                raise Usage("set decision items must be a nonempty list: " + sid)
            item_ids = set()
            for item in items:
                if not isinstance(item, dict):
                    raise Usage("decision items must be objects: " + sid)
                iid = item.get("id")
                if not isinstance(iid, str) or not iid.strip() or iid in item_ids:
                    raise Usage("decision items need unique nonempty string ids: " + sid)
                if not isinstance(item.get("description"), str) or not item["description"].strip():
                    raise Usage("decision item description must be nonempty text: " + sid)
                item_ids.add(iid)
            if "expected_count" in step and (type(step["expected_count"]) is not int or
                                             step["expected_count"] != len(items)):
                raise Usage("decision expected_count must equal items length: " + sid)


def validate_short_decisions(state):
    for step in state["steps"]:
        if step["kind"] != "decision" or step["status"] != "open":
            continue
        sid = step["id"]
        fields = [("title", step["title"], 15, None),
                  ("context", step.get("context", ""), 60, 3),
                  ("recommendation", step["recommendation"], None, 2)]
        fields += [("options.%s.label" % option["id"], option["label"], 12, None)
                   for option in step["options"]]
        for field, value, words, sentences in fields:
            if field == "context":
                value = "\n".join(line for kind, lines in text_blocks(value)
                                  if kind != "table" for line in lines)
            if words is not None and len(value.split()) > words:
                raise Usage("decision %s %s exceeds %d words" % (sid, field, words))
            if sentences is not None:
                parts = re.split(r"[.!?]+[\"')\]]*(?:\s+|$)", value)
                if sum(bool(part.strip()) for part in parts) > sentences:
                    raise Usage("decision %s %s exceeds %d sentences" % (sid, field, sentences))


def step_numbers(state, previous):
    if not isinstance(previous, dict):
        raise Usage("number snapshot must be an object")
    old_ids = {}
    for num, sid in previous.items():
        if not re.fullmatch(r"[1-9][0-9]*", num) or (sid is not None and
                (not isinstance(sid, str) or not sid or sid in old_ids)):
            raise Usage("invalid number snapshot")
        if sid is not None:
            old_ids[sid] = num
    numbers = previous.copy()
    for item in state["steps"] + state["after"]:
        num, sid = str(item["num"]), item.get("id")
        if sid in old_ids and old_ids[sid] != num:
            raise Usage("step number changed for " + sid)
        if num in numbers and numbers[num] is not None and numbers[num] != sid:
            raise Usage("step number %s belongs to %s" % (num, numbers[num]))
        if num not in numbers or numbers[num] is None:
            numbers[num] = sid
    return numbers


def esc(value):
    return html.escape(str(value), quote=True)


def validate_reference_links(state):
    if state.get("repo"):
        return

    def check(value, path):
        if isinstance(value, str):
            for match in LINK.finditer(value):
                if ((match["number"] and not match["repo"] and "#" in match[0]) or
                        (match["target"] and re.fullmatch(r"#[0-9]+", match["target"]))):
                    raise Usage("missing repo for issue reference in " + path)
        elif isinstance(value, list):
            for index, item in enumerate(value):
                check(item, "%s[%d]" % (path, index))
        elif isinstance(value, dict):
            for key, item in value.items():
                check(item, path + "." + key)

    def fields(value, names, path):
        for name in names:
            if name in value:
                check(value[name], path + "." + name)

    fields(state, ("title", "goal", "now", "updated", "done", "side_notes"), "state")
    for index, step in enumerate(state["steps"]):
        path = "state.steps[%d]" % index
        if step["status"] == "open" and step.get("priority") == "high":
            fields(step, ("priority_reason",), path)
        fields(step, ("title", "where", "why", "success", "time") if step["kind"] == "command" else
               ("title", "context", "recommendation", "ruling", "built"), path)
        if step["status"] == "done":
            fields(step, ("result",) if step["kind"] == "command" else ("answer",), path)
        elif step["kind"] == "command":
            for preview_index, preview in enumerate(step.get("previews", [])):
                preview_path = "%s.previews[%d]" % (path, preview_index)
                check(preview["title"], preview_path + ".title")
        if step["kind"] == "decision":
            if step["status"] == "open" and "direct" in step:
                fields(step["direct"], ("text",), path + ".direct")
            if step.get("scope") == "set":
                for item_index, item in enumerate(step.get("items", [])):
                    fields(item, ("description",), "%s.items[%d]" % (path, item_index))
            for option_index, option in enumerate(step.get("options", [])):
                fields(option, ("id", "label"), "%s.options[%d]" % (path, option_index))
            if "jury" in step:
                fields(step["jury"], ("agreement",), path + ".jury")
                for row_index, row in enumerate(step["jury"]["lines"]):
                    fields(row, ("juror", "model"),
                           "%s.jury.lines[%d]" % (path, row_index))
            for note_id, answer in step.get("replies", {}).items():
                check(answer, path + ".replies." + note_id)
                if note_id in step.get("notes", {}):
                    check(step["notes"][note_id], path + ".notes." + note_id)
    for index, item in enumerate(state["after"]):
        fields(item, ("owner", "title"), "state.after[%d]" % index)
    if len(state["sessions"]) > 1:
        for index, row in enumerate(state["sessions"]):
            fields(row, ("session", "owns", "state"), "state.sessions[%d]" % index)
    for index, item in enumerate(state.get("appendix", [])):
        fields(item, ("title",), "state.appendix[%d]" % index)
    for index, group in enumerate(state.get("groups", [])):
        if any(step["status"] == "open" and step["id"] in group["steps"] for step in state["steps"]):
            check(group["title"], "state.groups[%d].title" % index)


def trim_url(url):
    while True:
        previous = url
        url = url.rstrip(".,;:!?*]")
        while url.endswith(")") and url.count(")") > url.count("("):
            url = url[:-1]
        if url == previous:
            return url


def linked_text(value, repo, markdown=False):
    text = md_text if markdown else esc
    value = str(value)
    parts, end = [], 0
    for match in LINK.finditer(value):
        parts.append(text(value[end:match.start()]))
        if match["code"] is not None:
            code = text(match["code"])
            ticks = text(match["ticks"])
            span = ticks + code + ticks if markdown else '<code>' + code + '</code>'
            url_match = LINK.fullmatch(match["code"])
            if url_match and url_match["url"]:
                url = quote(match["code"], safe="/:?#[]@!$&'*+,;=%-._~")
                span = ("[`%s`](%s)" % (match["code"], url) if markdown else
                        '<a href="%s">%s</a>' % (esc(url), span))
            parts.append(span)
            end = match.end()
            continue
        label = match["label"]
        url = match["target"] or match["autolink"] or match["url"]
        tail = ""
        if match["url"]:
            url = trim_url(url)
            tail = match[0][len(url):]
        if match["target"] and not url.startswith(("http://", "https://")):
            reference = re.fullmatch(r"(?:(?P<repo>" + REPO + r"))?#(?P<number>[0-9]+)", url)
            if not reference or not (reference["repo"] or repo):
                parts.append(text(match[0]))
                end = match.end()
                continue
            url = "https://github.com/%s/issues/%s" % (reference["repo"] or repo, reference["number"])
        if not url:
            target_repo = match["repo"] or repo
            if not target_repo:
                parts.append(text(match[0]))
                end = match.end()
                continue
            url = "https://github.com/%s/issues/%s" % (target_repo, match["number"])
        if label is None:
            label = match["autolink"] or (url if match["url"] else match[0])
        url = quote(url, safe="/:?#[]@!$&'*+,;=%-._~")
        parts.append(("[%s](%s)" % (text(label), url) if markdown else
                      '<a href="%s">%s</a>' % (esc(url), text(label))) + text(tail))
        end = match.end()
    parts.append(text(value[end:]))
    return "".join(parts)


def table_cells(line):
    cells = re.split(r"(?<!\\)\|", line.strip())
    if not cells[0]:
        cells.pop(0)
    if cells and not cells[-1]:
        cells.pop()
    return [cell.strip().replace(r"\|", "|") for cell in cells]


def text_blocks(value):
    lines = value.splitlines() if "\n" in value else [value]
    blocks = []
    current = None
    fence = None
    index = 0
    while index < len(lines):
        line = lines[index]
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
        if marker:
            ticks = marker[1]
            if fence is None:
                fence = ticks
            elif ticks[0] == fence[0] and len(ticks) >= len(fence):
                fence = None
        if not line.strip():
            current = None
            index += 1
            continue
        if fence is None and "|" in line and index + 1 < len(lines) and "|" in lines[index + 1]:
            header, separator = table_cells(line), table_cells(lines[index + 1])
            if header and len(header) == len(separator) and all(re.fullmatch(r":?-+:?", cell) for cell in separator):
                rows = [line, lines[index + 1]]
                index += 2
                while index < len(lines) and "|" in lines[index] and lines[index].strip():
                    rows.append(lines[index])
                    index += 1
                blocks.append(("table", rows))
                current = None
                continue
        kind = "list" if line.startswith("- ") else "paragraph"
        if current is None or kind != current[0]:
            current = (kind, [])
            blocks.append(current)
        current[1].append(line[2:] if kind == "list" else line)
        index += 1
    return blocks


def prose_html(value, text, label="", class_name=""):
    parts = []
    prefix = '<strong>%s:</strong> ' % esc(label) if label else ""
    for kind, lines in text_blocks(value):
        if kind == "table":
            if prefix:
                parts.append('<p>%s</p>' % prefix.rstrip())
            header = table_cells(lines[0])
            rows = ['<thead><tr>' + ''.join('<th>%s</th>' % text(cell) for cell in header) + '</tr></thead>']
            rows.append('<tbody>')
            for line in lines[2:]:
                cells = (table_cells(line) + [""] * len(header))[:len(header)]
                rows.append('<tr>' + ''.join('<td>%s</td>' % text(cell) for cell in cells) + '</tr>')
            rows.append('</tbody>')
            parts.append('<div class="table-scroll"><table>' + ''.join(rows) + '</table></div>')
        elif kind == "list":
            if prefix:
                parts.append('<p>%s</p>' % prefix.rstrip())
            parts.append('<ul>' + ''.join('<li>%s</li>' % text(line) for line in lines) + '</ul>')
        else:
            parts.append('<p>%s%s</p>' % (prefix, text("\n".join(lines))))
        prefix = ""
    body = ''.join(parts)
    if class_name:
        if len(parts) == 1 and body.startswith('<p>'):
            return '<p class="%s">%s' % (esc(class_name), body[3:])
        return '<div class="%s">%s</div>' % (esc(class_name), body)
    return body


def prose_md(value, text, label=""):
    parts = []
    prefix = label + ": " if label else ""
    for kind, lines in text_blocks(value):
        if kind == "table":
            if prefix:
                parts.append(prefix.rstrip())
            parts.append("\n".join(lines))
        elif kind == "list":
            if prefix:
                parts.append(prefix.rstrip())
            parts.append("\n".join("- " + text(line) for line in lines))
        else:
            parts.append(prefix + text("\n".join(lines)))
        prefix = ""
    return "\n\n".join(parts)


def ordered_steps(state, status):
    return sorted((s for s in state["steps"] if s["status"] == status),
                  key=priority_key if status == "open" else lambda s: s["num"])


def priority_key(step):
    return ("high", "medium", "low").index(step["priority"]), not waiting(step), step["num"]


def jury_rows(step):
    rows = []
    label = jury_label(step)
    for row in sorted(step["jury"]["lines"], key=lambda row: row["juror"]):
        option, conditional, outcome = None, False, ""
        if "status" in row:
            outcome = "no reply" if row["status"].startswith("no reply, exit ") else row["status"]
        elif "pick" not in row:
            outcome = "no pick line" + ("; no reason line" if "reason" not in row else "")
        elif "reason" not in row or not source_value(row["reason"], "REASON", label)[1]:
            outcome = "no reason line"
        else:
            pick = source_value(row["pick"], "PICK", label)[1]
            authored = [candidate for candidate in step["options"] if not candidate.get("proposed")]
            exact = next((candidate for candidate in authored if candidate["id"] == pick), None)
            if exact is not None:
                option = exact["id"]
            elif pick.startswith("new:") and pick[4:].strip():
                option = next((candidate["id"] for candidate in step["options"]
                               if candidate["label"] == pick[4:].strip()), None)
            else:
                for candidate in authored:
                    oid = candidate["id"]
                    match = re.fullmatch(re.escape(oid) + r"[.,;: ]+(.*)", pick)
                    if match:
                        option = oid
                        conditional = bool(match[1].strip())
                        break
            if option is None:
                outcome = "abstained" if pick == "none" and not any(o["id"] == "none" for o in step["options"]) else "unmatched pick"
        rows.append((row, option, conditional, outcome))
    return rows


def jury_support(step):
    support = {entry["juror"]: entry for entry in step["jury"].get("support", [])}
    rows = []
    for row, option, conditional, outcome in jury_rows(step):
        entry = support.get(row["juror"])
        if entry is not None and entry.get("outcome") != "unmatched pick":
            option, conditional, outcome = entry["option"], entry["conditional"], entry["outcome"]
        rows.append((row, option, conditional, outcome))
    return rows


def recommendation_parts(step):
    value = step.get("recommendation", "").strip()
    value = re.sub(r"^Mine(?: \(no vote\))?:\s*", "", value, count=1, flags=re.I)
    choice = re.sub(r"^(?:I recommend|Recommend|Recommended|Recommendation:|Use|Pick|Choose|"
                    r"Option|Provisional|Panel majority:)\s+", "", value, count=1, flags=re.I)
    for option in step.get("options", []):
        match = re.match(re.escape(option["id"]) + r"(?=$|[\s:;,.-])", choice)
        if match:
            detail = value if choice[match.end():].strip(" \t\r\n:;,.-") else ""
            return option["id"], detail
    return None, value


def recommendation_marker(step):
    value = step.get("recommendation", "").strip()
    if re.match(r"^Mine \(no vote\):", value, re.I):
        return "Mine"
    if re.match(r"^Panel majority:", value, re.I):
        return "panel majority"
    return "recommended"


def juror_name(row):
    name = row["juror"]
    return name.capitalize() if name.islower() else name


def backing_text(step, option, rows, text, conditional_text):
    backers = [(row, conditional) for row, oid, conditional, outcome in rows if oid == option["id"]]
    captions = []
    if option.get("proposed") and backers:
        captions.append("Proposed by: " + ", ".join(text(juror_name(row)) for row, conditional in backers))
    elif backers:
        captions.append(", ".join(conditional_text(row) if conditional else text(juror_name(row))
                        for row, conditional in backers))
    if recommendation_parts(step)[0] == option["id"]:
        captions.append(recommendation_marker(step))
    return "; ".join(captions)


def no_backing(rows, text):
    outcomes = [text(row["juror"]) + ": " + text(outcome) for row, oid, conditional, outcome in rows if oid is None]
    return "No option backed: " + "; ".join(outcomes) if outcomes else ""


def majority_caption(rows):
    replying = sum(outcome != "no reply" for row, oid, conditional, outcome in rows)
    counts = {}
    for row, oid, conditional, outcome in rows:
        if oid is not None and not conditional:
            counts[oid] = counts.get(oid, 0) + 1
    for oid, count in counts.items():
        if count > replying / 2:
            return "Majority: %s, %d of %d replying" % (oid, count, replying)
    return ""


RULING_GUIDANCE = ("Pick the ruled option to confirm, another option to replace it, or send a note; "
                   "then say check in the conversation that owns this page.")
WAITING_GUIDANCE = ("Pick an option or send a note; work that depends on this decision waits for your ruling. "
                    "Then say check in the conversation that owns this page.")
WAITING_LABEL = "Waiting for your ruling"
REVIEW_LABEL = "Decided for you, no action needed"


def waiting(step):
    return step["status"] == "open" and step.get("waiting") is True


def applied_ruling(step):
    return (step["status"] == "open" and not waiting(step) and "jury" in step and
            bool(step.get("ruling")) and not step["ruling"].startswith("Not applied"))


def review_steps(state):
    return sorted((step for step in state["steps"] if applied_ruling(step)), key=lambda step: step["num"])


def ruling_summary(step, text):
    title = text(" ".join(step["title"].split()))
    ruling = esc(" ".join(step["ruling"].split()))
    return "%d. %s - %s" % (step["num"], title, ruling)


def options_html(step, text, rows=()):
    body = '<div class="options">'
    for option in step.get("options", []):
        caption = backing_text(step, option, rows, text,
            lambda row: '<span title="%s">%s (if ...)</span>' % (esc(row["pick"]), text(juror_name(row))))
        label_text = text if step["status"] == "done" else esc
        label = "%s: %s" % (esc(option["id"]), label_text(option["label"]))
        body += '<div>' + (label if step["status"] == "done" else
            '<button type="button" disabled data-option="%s" aria-pressed="false">%s</button>' % (esc(option["id"]), label))
        if caption:
            body += '<span class="backing"> -- %s</span>' % caption
        body += '</div>'
    body += '</div>'
    detail = recommendation_parts(step)[1]
    if detail:
        body += prose_html(detail, text, "Mine (no vote)" if recommendation_marker(step) == "Mine" else "Recommendation")
    return body


def jury_html(step, text):
    rows = jury_support(step)
    body = options_html(step, text, rows)
    if majority_caption(rows):
        body += '<p>%s</p>' % esc(majority_caption(rows))
    if no_backing(rows, text):
        body += '<p>%s</p>' % no_backing(rows, text)
    body += '<h4>Juror advice</h4>'
    for row, oid, conditional, outcome in rows:
        body += '<div class="jury-line"><p>%s (%s)</p>' % (text(row["juror"]), text(row["model"]))
        for field in ("pick", "reason", "status"):
            if field in row:
                body += '<pre>\n%s</pre>' % esc(row[field])
        if outcome:
            body += '<p>%s</p>' % esc(outcome)
        body += '</div>'
    if step["jury"].get("agreement"):
        body += '<p><strong>Agreement:</strong> %s</p>' % text(step["jury"]["agreement"])
    return body


def open_entries(state):
    steps = [step for step in ordered_steps(state, "open") if not applied_ruling(step)]
    units, grouped = [], set()
    for group in state.get("groups", []):
        members = [step for step in steps if step["id"] in group["steps"]]
        if members:
            units.append((group["title"], members))
            grouped.update(step["id"] for step in members)
    units.extend((None, [step]) for step in steps if step["id"] not in grouped)
    previous_group = True
    for title, members in sorted(units, key=lambda unit: priority_key(unit[1][0])):
        if title:
            yield title, min(step["num"] for step in members), None
        elif grouped and previous_group:
            yield "Other steps", members[0]["num"], None
        for step in members:
            yield None, step["num"], step
        previous_group = title is not None


def fence_for(text, minimum=3):
    return "`" * max(minimum, max((len(m[0]) + 1 for m in re.finditer(r"`+", text)), default=0))


def fenced(text, language="text"):
    fence = fence_for(text)
    return [fence + language, text + ("" if text.endswith("\n") else "\n") + fence, ""]


def md_code(text):
    delimiter = fence_for(text, 1)
    return delimiter + " " + text + " " + delimiter if text.startswith(("`", " ")) or text.endswith(("`", " ")) else delimiter + text + delimiter


def options_md(step, text, rows=()):
    lines = []
    for option in step.get("options", []):
        caption = backing_text(step, option, rows, text,
            lambda row: text(juror_name(row)) + " (if ...: " + md_code(row["pick"]) + ")")
        lines.append("- %s: %s%s" % (text(option["id"]), text(option["label"]), " -- **" + caption + "**" if caption else ""))
    lines += [""]
    detail = recommendation_parts(step)[1]
    if detail:
        lines += [prose_md(detail, text, "Mine (no vote)" if recommendation_marker(step) == "Mine" else "Recommendation"), ""]
    return lines


def jury_md(step, text):
    rows = jury_support(step)
    lines = options_md(step, text, rows)
    if majority_caption(rows):
        lines += [md_text(majority_caption(rows)), ""]
    if no_backing(rows, text):
        lines += [no_backing(rows, text), ""]
    lines += ["**Juror advice**", ""]
    for row, oid, conditional, outcome in rows:
        lines += ["%s (%s)" % (text(row["juror"]), text(row["model"])), ""]
        for field in ("pick", "reason", "status"):
            if field in row:
                lines += fenced(row[field])
        if outcome:
            lines += [text(outcome), ""]
    if step["jury"].get("agreement"):
        lines += ["Agreement: " + text(step["jury"]["agreement"]), ""]
    return lines


def replies_html(step, text):
    return "".join('<div class="reply" data-note="%s"><div class="viewer-note"%s>'
                   '<p>Your note:</p><p class="note-text" data-source="%s">%s</p></div>'
                   '<p>Reply: %s</p></div>' % (esc(nid), "" if nid in step.get("notes", {}) else " hidden",
                                              esc(step.get("notes", {}).get(nid, "")),
                                              text(step.get("notes", {}).get(nid, "")), text(answer))
                   for nid, answer in step.get("replies", {}).items())


def step_html(step, text):
    sid = esc(step["id"])
    title = "%d. %s" % (step["num"], text(step["title"]))
    finished = step["status"] == "done"
    if finished:
        head = '<details class="finished" data-step="%s" data-num="%d"><summary>%s</summary>' % (
            sid, step["num"], title)
    elif applied_ruling(step):
        head = '<details class="step" data-step="%s" data-num="%d"><summary>%s</summary>' % (
            sid, step["num"], ruling_summary(step, text))
    else:
        head = '<details open class="step" data-step="%s" data-num="%d"><summary>%s<span class="ran" hidden> - Ran; output awaits review.</span></summary>' % (
            sid, step["num"], title)
    if step["kind"] == "command":
        body = "".join(prose_html(step[field], text, label) if field in ("why", "success") else
                       '<p><strong>%s:</strong> %s</p>' % (label, text(step[field]))
                       for field, label in (("where", "Where"), ("why", "Why"), ("success", "Success")) if step.get(field))
        if step.get("time"):
            body += '<p><strong>Time:</strong> %s</p>' % text(step["time"])
        if not finished:
            for preview in step.get("previews", []):
                body += '<details class="appendix"><summary>%s - <code>%s</code></summary><div class="preview">%s</div></details>' % (
                    text(preview["title"]), esc(preview["path"]), preview_html(preview["path"]))
        if step.get("command"):
            copy = '' if finished else '<button type="button" class="copy">Copy command</button>'
            body += '<div class="command">%s<pre>\n%s</pre></div>' % (copy, esc(step["command"]))
        if not finished:
            body += '<label class="tick" hidden><input type="checkbox" disabled data-cmd="%s"> I ran this</label>' % command_hash(step["command"])
    else:
        body = '<p class="decision-state"><strong>%s</strong></p>' % WAITING_LABEL if waiting(step) else ""
        if step.get("context"):
            body += prose_html(step["context"], text)
        if not finished and "direct" in step:
            body += '<p><strong>Direct reason (%s):</strong> %s</p>' % (
                esc(step["direct"]["reason"]), text(step["direct"]["text"]))
        if step.get("scope") in ("single", "set"):
            body += '<p><strong>Scope: %s</strong></p>' % step["scope"]
        if step.get("scope") == "set" and step.get("items"):
            body += '<div class="inventory"><h3>Items (%d)</h3><ol>' % len(step["items"])
            body += ''.join('<li>%s <small>(%s)</small></li>' % (text(item["description"]), esc(item["id"]))
                            for item in step["items"])
            body += '</ol></div>'
        if "question" in step:
            body += '<details class="appendix"><summary>Question sent to the jury</summary><pre>\n%s</pre></details>' % esc(step["question"])
        if "jury" in step:
            body += jury_html(step, text)
        else:
            body += options_html(step, text)
        if step.get("ruling"):
            body += '<p><strong>Ruling:</strong> %s</p>' % text(step["ruling"])
        if step.get("built"):
            body += '<p><strong>Built:</strong></p><ul>' + ''.join('<li>%s</li>' % text(value)
                    for value in step["built"]) + '</ul>'
        if not finished:
            if waiting(step):
                body += '<p>%s</p>' % esc(WAITING_GUIDANCE)
            elif "jury" in step and step.get("ruling"):
                body += '<p>%s</p>' % esc(RULING_GUIDANCE)
            body += '<p class="pick" aria-live="polite">No option picked.</p><div class="notes"></div>'
        body += replies_html(step, text)
        if not finished:
            body += '<form><label>Note or question<textarea disabled></textarea></label><button disabled type="button">Send note</button></form>'
    if finished:
        result = step["result"] if step["kind"] == "command" else step["answer"]
        body = '<p>%s</p>' % text(result) + body
    else:
        priority = '<p><strong>Priority:</strong> %s</p>' % esc(step["priority"])
        if step["priority"] == "high":
            priority += prose_html(step["priority_reason"], text, "Why high")
        body = priority + body
    return head + '<div class="step-body">' + body + '</div></details>'


def render_html(state):
    text = lambda value: linked_text(value, state.get("repo"))
    review = "".join(step_html(step, text) for step in review_steps(state))
    after = "".join('<li value="%d" data-num="%d"%s><strong>%s:</strong> %s</li>' %
                    (item["num"], item["num"], ' data-step="%s"' % esc(item["id"]) if item.get("id") is not None else "",
                     text(item["owner"]), text(item["title"])) for item in state["after"])
    sessions = ""
    if len(state["sessions"]) > 1:
        sessions = '<section><h2>Sessions</h2><table><thead><tr><th>Session</th><th>Owns</th><th>State</th></tr></thead><tbody>'
        for row in state["sessions"]:
            sessions += '<tr>' + "".join('<td>%s</td>' % text(row[key]) for key in ("session", "owns", "state")) + '</tr>'
        sessions += '</tbody></table></section>'
    values = {
        "DOCUMENT_TITLE": esc(state["title"]), "TITLE": text(state["title"]), "GOAL": prose_html(state["goal"], text),
        "NOW": prose_html(state["now"], text, "Now", "now"), "UPDATED": text(state["updated"]),
        "OPEN": "".join('<h3 data-num="%d">%s</h3>' % (num, text(title)) if step is None else step_html(step, text)
                        for title, num, step in open_entries(state)),
        "REVIEW": '<section><details><summary>%s</summary>%s</details></section>' % (REVIEW_LABEL, review) if review else "",
        "AFTER": after, "SESSIONS": sessions,
        "DONE": "".join(step_html(s, text) for s in ordered_steps(state, "done")) +
                "".join('<p>%s</p>' % text(value) for value in state["done"]),
        "SIDE_NOTES": "".join('<li>%s</li>' % text(value) for value in state["side_notes"]),
        "APPENDIX": ('<section class="appendix"><h2>Appendix</h2>' + "".join(
            '<details><summary>%s</summary><pre>\n%s</pre></details>' % (text(item["title"]), esc(item["text"]))
            for item in state["appendix"]) + '</section>') if state.get("appendix") else "",
    }
    template = (Path(__file__).resolve().parent.parent / "template.html").read_text(encoding="utf-8")
    template = template.replace('<p>@@GOAL@@</p>', '@@GOAL@@').replace(
        '<p class="now"><strong>Now:</strong> @@NOW@@</p>', '@@NOW@@')
    return re.sub(r"@@([A-Z_]+)@@", lambda m: values[m[1]], template)


def md_text(value):
    text = re.sub(r"([\\`*_\[\]|<>~])", r"\\\1", str(value))
    text = re.sub(r"(?m)^([ \t]*)(#{1,6}|[-+])(?=[ \t]|$)", r"\1\\\2", text)
    text = re.sub(r"(?m)^([ \t]*\d+)([.)])(?=[ \t]|$)", r"\1\\\2", text)
    return re.sub(r"(?m)^([ \t]*)(-+|=+)([ \t]*)$", r"\1\\\2\3", text)


def decision_md(step, text):
    lines = ["**%s**" % WAITING_LABEL, ""] if waiting(step) else []
    if step.get("context"):
        lines += [prose_md(step["context"], text), ""]
    if step["status"] == "open" and "direct" in step:
        lines += ["Direct reason (%s): %s" % (step["direct"]["reason"], text(step["direct"]["text"])), ""]
    if step.get("scope") in ("single", "set"):
        lines += ["Scope: " + step["scope"], ""]
    if step.get("scope") == "set" and step.get("items"):
        lines += ["Items (%d):" % len(step["items"]), ""]
        lines += ["%d. %s (%s)" % (index, text(item["description"]), text(item["id"]))
                  for index, item in enumerate(step["items"], 1)] + [""]
    if "question" in step:
        lines += ["Question sent to the jury:", ""] + fenced(step["question"])
    if "jury" in step:
        lines += jury_md(step, text)
    else:
        lines += options_md(step, text)
    if step.get("ruling"):
        if lines and lines[-1] != "":
            lines += [""]
        lines += ["Ruling: " + text(step["ruling"]), ""]
    if step.get("built"):
        if lines and lines[-1] != "":
            lines += [""]
        lines += ["Built:", ""] + ["- " + text(value) for value in step["built"]]
    if step["status"] == "open":
        if waiting(step):
            guidance = ("Reply in chat with the step number and your choice, note or question; "
                        "work that depends on this decision waits for your ruling.")
        elif "jury" in step and step.get("ruling"):
            guidance = ("Reply in chat with the step number and the ruled option to confirm it, "
                        "another option to replace it, or a note.")
        else:
            guidance = "Reply in chat with the step number and your choice, note or question."
        lines += ["", guidance, ""]
    for nid, answer in step.get("replies", {}).items():
        if lines and lines[-1] != "":
            lines += [""]
        if nid in step.get("notes", {}):
            lines += ["Your note:", "", "> " + text(step["notes"][nid]).replace("\n", "\n> "), ""]
        lines += ["Reply: " + text(answer), ""]
    return lines


def priority_md(step, text):
    lines = ["Priority: " + step["priority"], ""]
    if step["priority"] == "high":
        lines += [prose_md(step["priority_reason"], text, "Why high"), ""]
    return lines


def render_md(state):
    text = lambda value: linked_text(value, state.get("repo"), markdown=True)
    review = review_steps(state)
    lines = ["# " + text(state["title"]), "", prose_md(state["goal"], text), "",
             prose_md(state["now"], text, "Now"), "", "Updated: " + text(state["updated"]), ""]
    if review:
        lines += ["<section>", ""]
    lines += ["## Needs you", ""]
    entries = list(open_entries(state))
    heading = "####" if any(step is None for title, num, step in entries) else "###"
    for title, num, step in entries:
        if step is None:
            lines += ["### " + text(title), ""]
            continue
        lines += ["%s %d. %s" % (heading, step["num"], text(step["title"])), ""]
        lines += priority_md(step, text)
        if step["kind"] == "command":
            for field, label in (("where", "Where"), ("why", "Why"), ("success", "Success"), ("time", "Time")):
                if step.get(field):
                    lines += [prose_md(step[field], text, label) if field in ("why", "success") else
                              label + ": " + text(step[field]), ""]
            for preview in step.get("previews", []):
                lines += [text(preview["title"]) + " - " + md_code(preview["path"]), ""] + ["> " + line for line in read_source(preview["path"]).splitlines()] + [""]
            lines += fenced(step["command"], "bash")
            lines += ["Reply in chat with the step number.", ""]
        else:
            lines += decision_md(step, text)
    if review:
        lines += ["</section>", "", "<details><summary>" + REVIEW_LABEL + "</summary>", ""]
        html_text = lambda value: linked_text(value, state.get("repo"))
        for step in review:
            lines += ["<details>", "<summary>" + ruling_summary(step, html_text) + "</summary>", ""]
            lines += priority_md(step, text)
            lines += decision_md(step, text)
            lines += ["</details>", ""]
        lines += ["</details>", ""]
    lines += ["## After that", ""]
    for item in state["after"]:
        lines += ["- Step %d: %s: %s" % (item["num"], text(item["owner"]), text(item["title"]))]
    lines += [""]
    if len(state["sessions"]) > 1:
        lines += ["## Sessions", "", "| Session | Owns | State |", "| --- | --- | --- |"]
        for row in state["sessions"]:
            lines += ["| " + " | ".join(text(row[k]).replace("\n", " ") for k in ("session", "owns", "state")) + " |"]
        lines += [""]
    lines += ["## Done so far", ""]
    for step in ordered_steps(state, "done"):
        result = step.get("result", "") if step["kind"] == "command" else step.get("answer", "")
        summary = "%d. %s" % (step["num"], step["title"])
        lines += ["<details>", "<summary>" + linked_text(summary, state.get("repo")) + "</summary>", "", text(result), ""]
        if step["kind"] == "decision":
            lines += decision_md(step, text)
        else:
            for field, label in (("where", "Where"), ("why", "Why"), ("success", "Success"), ("time", "Time")):
                if step.get(field):
                    lines += [prose_md(step[field], text, label) if field in ("why", "success") else
                              label + ": " + text(step[field]), ""]
            if step.get("command"):
                lines += fenced(step["command"], "bash")
        lines += ["</details>", ""]
    lines += ["- " + text(value) for value in state["done"]]
    lines += ["", "## Side notes", ""] + ["- " + text(value) for value in state["side_notes"]]
    if state.get("appendix"):
        lines += ["", "## Appendix", ""]
        for item in state["appendix"]:
            lines += ["### " + text(item["title"]), ""] + fenced(item["text"])
    return "\n".join(lines) + "\n"


def response_body(body, name, source):
    fields = {"ticks": {"done": bool, "cmd": str}, "picks": {"option": str},
              "notes": {"step": str, "text": str}}[name]
    if not isinstance(body, dict):
        raise Usage(str(source) + ": body must be an object")
    for field, kind in fields.items():
        if field not in body:
            raise Usage(str(source) + ": missing " + field)
        if type(body[field]) is not kind:
            raise Usage(str(source) + ": invalid " + field)
    if "at" in body and not isinstance(body["at"], str):
        raise Usage(str(source) + ": invalid at")
    return body


def collection(db, name):
    folder = db / name
    if not folder.exists():
        return {}
    if not folder.is_dir():
        raise Usage(str(folder) + " must be a collection directory")
    rows = {}
    for path in sorted(folder.glob("*.json")):
        # ArtifactData out_dir writes '~' in document ids as '@' in filenames.
        rows[path.stem.replace("@", "~")] = response_body(load(path), name, path)
    return rows


def readback(state, path, sources, name=None, replace=False):
    record_path = Path(path).with_suffix(".readback.json")
    names = ("ticks", "picks", "notes")
    responses = {key: {} for key in names}
    read_at = {}
    if record_path.exists():
        previous = load(record_path)
        if isinstance(previous.get("read_at"), dict):
            read_at.update(previous["read_at"])
        for row in previous["responses"]:
            responses[row["collection"]][row["id"]] = row
    read_names = set()
    if len(sources) == 1 and Path(sources[0]).is_dir():
        if name is not None:
            raise Usage("--collection is only for JSON-lines input")
        for key in names:
            if (Path(sources[0]) / key).exists():
                responses[key] = collection(Path(sources[0]), key)
                read_names.add(key)
    else:
        if name is not None and len(sources) != 1:
            raise Usage("--collection requires one JSON-lines file")
        for source in sources:
            key = name or Path(source).stem
            if key not in names:
                raise Usage(str(source) + ": name the file ticks.jsonl, picks.jsonl, or notes.jsonl, or use --collection")
            # Only unfiltered queries can replace responses omitted after a deletion.
            if replace and key not in read_names:
                responses[key] = {}
            read_names.add(key)
            for number, line in enumerate(read_source(source).splitlines(), 1):
                if not line.strip():
                    continue
                doc = json.loads(line)
                label = "%s:%d" % (source, number)
                if not isinstance(doc, dict) or not isinstance(doc.get("id"), str) or not doc["id"]:
                    raise Usage(label + ": expected a document with id and data")
                body = response_body(doc.get("data"), key, label)
                responses[key][doc["id"]] = dict(body, updatedAt=doc.get("updatedAt"))
    report = read_responses(state, responses)
    stamp = datetime.now(timezone.utc).isoformat()
    read_at.update(dict.fromkeys(sorted(read_names), stamp))
    record = {"read_at": read_at, "responses": [
        dict(body, collection=key, id=sid) for key, docs in responses.items() for sid, body in docs.items()]}
    record_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return report


def check_readback(state, path):
    if not state.get("url"):
        return
    record_path = Path(path).with_suffix(".readback.json")
    if not record_path.exists():
        raise Usage("missing readback for %s; run read before rendering" % path)
    record = load(record_path)
    pending = []
    for name in ("ticks", "picks", "notes"):
        try:
            read_at = datetime.fromisoformat(record["read_at"][name].replace("Z", "+00:00"))
            age = datetime.now(timezone.utc) - read_at
        except (KeyError, TypeError, ValueError, AttributeError):
            pending.append("%s not read: missing or invalid readback timestamp; list %s into DBDIR, "
                           "creating DBDIR/%s when the list is empty, or pass %s.jsonl" % (name, name, name, name))
            continue
        if age < timedelta(0) or age > timedelta(minutes=15):
            pending.append("%s readback is stale; read again before rendering" % name)
    steps = {step["id"]: step for step in state["steps"]}
    for row in record["responses"]:
        name, sid = row["collection"], row["id"]
        step = steps.get(row.get("step") if name == "notes" else sid, {})
        if name == "notes":
            if not step:
                pending.append("note %s on removed step %s: restore the step or delete the note, "
                               "then read notes unfiltered with --replace or a fresh DBDIR snapshot" % (sid, row["step"]))
            elif not step.get("replies", {}).get(sid):
                pending.append("note %s on %s: apply the response with a reply" % (sid, row["step"]))
        elif step.get("status") == "open":
            if name == "picks" and row.get("option") and step.get("seen_pick") != {
                    "option": row["option"], "at": row.get("at")}:
                pending.append("%s: apply pick %s or record seen_pick with option and at" % (sid, row["option"]))
            elif name == "ticks" and row.get("done") is True and row.get("cmd") == command_hash(step.get("command", "")):
                pending.append("%s: apply the matching tick and mark the command done" % sid)
    if pending:
        raise Usage("settle responses before rendering:\n" + "\n".join(pending))


def response_rows(state, responses):
    ticks, picks, notes = (responses[name] for name in ("ticks", "picks", "notes"))
    for step in sorted(state["steps"], key=lambda s: s["num"]):
        lines = []
        answered = False
        sid = step["id"]
        if step["kind"] == "command":
            if step["status"] == "done":
                lines.append("%d. %s: done" % (step["num"], sid))
            else:
                tick = ticks.get(sid, {})
                current = tick.get("cmd") == command_hash(step.get("command", ""))
                answered = tick.get("done") is True and current
                lines.append("%d. %s: %s%s" % (step["num"], sid, "ticked" if answered else "not ticked",
                                             " (stale command hash)" if tick and not current else ""))
        else:
            if step["status"] == "done":
                lines.append("%d. %s: answer %s" % (step["num"], sid, step["answer"].replace("\n", "\n    ")))
            else:
                pick = picks.get(sid, {}).get("option") or None
                answered = any(option["id"] == pick for option in step.get("options", []))
                answer = str(pick) if answered else "none"
                if pick is not None and not answered:
                    answer += " (stale option %s)" % pick
                lines.append("%d. %s: pick %s" % (step["num"], sid, answer))
                answered = answered and step.get("seen_pick") != {"option": pick, "at": picks.get(sid, {}).get("at")}
            for nid, note in sorted(notes.items(), key=lambda item: item[1].get("at", "")):
                if note.get("step") == sid and nid not in step.get("replies", {}):
                    lines.append("  Unanswered note %s: %s" % (nid, note.get("text", "").replace("\n", "\n    ")))
        yield step, answered, lines


def read_responses(state, responses):
    return "\n".join(line for _, _, lines in response_rows(state, responses) for line in lines) + "\n"


def convert_jury(state, args):
    validate(state)
    targets = [step for step in sorted(state["steps"], key=lambda step: step["num"])
               if step["kind"] == "decision" and "jury" in step and
               all(not any(field in row for field in ("pick", "reason", "status"))
                   for row in step["jury"]["lines"])]
    if not targets:
        raise Usage("no target decisions; start from a roster-only scaffold")
    roster = {row["juror"]: row["model"] for row in targets[0]["jury"]["lines"]}
    for step in targets:
        if {row["juror"]: row["model"] for row in step["jury"]["lines"]} != roster:
            raise Usage("inconsistent jury roster for " + step["id"])
        if not any(not option.get("proposed") for option in step.get("options", [])):
            raise Usage("target %s needs at least one authored option" % step["id"])
    sources = {}
    for field in ("reply", "failed"):
        for argument in getattr(args, field):
            juror, sep, path = argument.partition("=")
            if not sep or not juror or not path or not Path(path).is_absolute():
                raise Usage("--%s needs juror=path with an absolute file path: %s" % (field, argument))
            if juror not in roster:
                raise Usage("unknown juror: " + juror)
            if juror in sources:
                raise Usage("duplicate source for juror: " + juror)
            sources[juror] = (field, path, read_source(path))
    missing = sorted(set(roster) - set(sources))
    if missing:
        raise Usage("missing reply or failure file for juror: " + ", ".join(missing))
    if not args.sentinel.strip() or len(args.sentinel.splitlines()) != 1:
        raise Usage("sentinel must be one nonblank line")
    labels = [jury_label(step) for step in targets]
    if None in labels and len(targets) != 1:
        raise Usage("bare prefixes require a single target decision")
    if len(set(labels)) != len(labels):
        label = next(label for label in labels if labels.count(label) > 1)
        ids = ", ".join(step["id"] for step in targets if jury_label(step) == label)
        raise Usage("duplicate source label %s in target decisions: %s" % (label, ids))
    label_pattern = "|".join([re.escape(label) for label in sorted(
        (label for label in labels if label is not None), key=lambda label: (-len(label), label))] + [r"[^\s]+?"])
    evidence = {}
    for juror in sorted(roster):
        field, path, text = sources[juror]
        lines = text.splitlines()
        if field == "failed":
            if not lines or not re.fullmatch(r"no reply, exit -?[0-9]+", lines[0]):
                raise Usage("failure file for juror %s must start with no reply, exit <integer>: %s" % (juror, path))
            evidence[juror] = {sid: {"status": text} for sid in labels}
            continue
        end = len(lines) - 1
        while end >= 0 and not lines[end].strip():
            end -= 1
        if end < 0 or lines[end].strip() != args.sentinel:
            evidence[juror] = {sid: {"status": "truncated"} for sid in labels}
            continue
        extracted = {sid: {} for sid in labels}
        opening = True
        for line in lines[:end]:
            if not line.strip():
                continue
            if opening and re.fullmatch(r"[ \t]*```[^`]*", line):
                opening = False
                continue
            opening = False
            match = re.fullmatch(r"[ \t]*(PICK|REASON)(?: (" + label_pattern + r"))?:([^\r\n]*)", line)
            if match is None:
                break
            prefix, sid = match[1], match[2]
            if sid is None and None not in labels:
                raise Usage("unlabelled %s from juror %s in %s; set jury.label to null for one bare target" % (prefix, juror, path))
            if sid not in labels:
                if any("jury" in step and jury_label(step) == sid for step in state["steps"]):
                    raise Usage("label %s from juror %s in %s names a decision that is not a roster-only target" %
                                (sid, juror, path))
                raise Usage("unknown target label %s from juror %s in %s" % (sid, juror, path))
            key = prefix.lower()
            if key in extracted[sid]:
                raise Usage("duplicate %s for %s from juror %s in %s" % (prefix, sid, juror, path))
            extracted[sid][key] = line
        evidence[juror] = {sid: fields or {"status": "no pick line; no reason line"}
                           for sid, fields in extracted.items()}
    for step in targets:
        sid = step["id"]
        label = jury_label(step)
        step["jury"]["lines"] = [dict(juror=juror, model=roster[juror], **evidence[juror][label])
                                  for juror in sorted(roster)]
        for row in step["jury"]["lines"]:
            if "pick" not in row or "reason" not in row or not source_value(row["reason"], "REASON", label)[1]:
                continue
            pick = source_value(row["pick"], "PICK", label)[1]
            proposal = pick[4:].strip() if pick.startswith("new:") else ""
            if not proposal or any(option["label"] == proposal for option in step["options"]):
                continue
            oid = next((letter for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
                        if not any(option["id"] == letter for option in step["options"])), None)
            if oid is None:
                raise Usage("no unused option letter for %s from juror %s" % (sid, row["juror"]))
            step["options"].append({"id": oid, "label": proposal, "proposed": True})
        step["jury"]["support"] = [dict(juror=row["juror"], option=option, conditional=conditional, outcome=outcome)
                                   for row, option, conditional, outcome in jury_rows(step)]
        # Resolve full proposals before shortening labels; source replies retain the exact text.
        for option in step["options"]:
            if option.get("proposed") and len(option["label"].split()) > 12:
                option["label"] = " ".join(option["label"].split()[:12])
    named = any("label" in step["jury"] for step in targets)

    def caption(step):
        if not named:
            return step["id"]
        label = jury_label(step)
        return "%s (%s)" % (step["title"], "single question" if label is None else label)

    label_range = caption(targets[0])
    if len(targets) > 1:
        label_range += " to " + caption(targets[-1])
    question = read_source(args.question)
    for step in targets:
        step["question"] = question
    appendix = state.setdefault("appendix", [])
    for juror in sorted(roster):
        if sources[juror][0] == "reply":
            appendix.append({"title": "Reply from %s (%s) for %s" % (juror, roster[juror], label_range),
                             "text": sources[juror][2]})
    validate(state, render=True)
    output = Path(args.output)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=output.parent,
                                         prefix="." + output.name + ".", suffix=".tmp", delete=False) as draft:
            temporary = Path(draft.name)
            draft.write(json.dumps(state, indent=2, ensure_ascii=False) + "\n")
        os.replace(temporary, output)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def sibling_script(name):
    return runpy.run_path(str(Path(__file__).with_name(name)), run_name="handback_library")


def check_previews(step, checker):
    block = list(enumerate(step["command"].splitlines(), 1))
    paths, _, inline = checker["posting_files"](block)
    if inline:
        raise Usage("step %s inline body must use a previewed body file" % step["id"])
    previews = {os.path.realpath(preview["path"]) for preview in step.get("previews", [])}
    for _, _, path, required in paths:
        if required and path not in previews:
            raise Usage("step %s missing preview for body file: %s" % (step["id"], path))


def command_parts(command):
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|{}()")
    lexer.whitespace_split = True
    part = []
    try:
        for word in lexer:
            if word and all(char in ";&|{}()" for char in word):
                if part:
                    yield part
                    part = []
            else:
                part.append(word)
        if part:
            yield part
    except ValueError:
        return


def command_options(words, valued):
    options, operands = {}, []
    words = iter(words)
    for word in words:
        if word == "--":
            operands.extend(words)
            break
        key, separator, value = word.partition("=")
        if key in valued:
            options[key] = value if separator else next(words, "")
        elif not word.startswith("-"):
            operands.append(word)
    return options, operands


def why_links(why, repo):
    for match in LINK.finditer(why):
        url = match["target"] or match["autolink"] or match["url"]
        if not url or not url.startswith(("https://", "http://")):
            reference_repo, number = match["repo"], match["number"]
            if match["target"]:
                reference = re.fullmatch(r"(" + REPO + r")?#([0-9]+)", match["target"])
                if not reference:
                    continue
                reference_repo, number = reference.groups()
            if not number or not (reference_repo or repo):
                continue
            url = "https://github.com/%s/issues/%s" % (reference_repo or repo, number)
        parsed = urlsplit(trim_url(url) if match["url"] else url)
        if parsed.hostname == "github.com":
            yield unquote(parsed.path).rstrip("/")


def check_targets(state, step):
    why = step["why"]
    links = list(why_links(why, state.get("repo")))

    def branch_reference(branch, owner=None):
        if any(re.fullmatch(r"/" + (re.escape(owner) if owner else r"[^/]+") +
                            r"/[^/]+/(?:tree|releases/tag)/" + re.escape(branch), path) for path in links):
            return True
        return (re.search(r"(?<![\w/.-])" + re.escape(branch) + r"(?![\w/-]|\.[\w/.-])", why) and
                re.search(r"\blocal(?:[ -]only| branch)\b", why, re.IGNORECASE) and
                re.search(r"(?<![\w:/])/(?:[^\s<>()]+)", why))

    for words in command_parts(step["command"]):
        missing = []
        if words[0] == "git":
            args = words[1:]
            while args and args[0].startswith("-"):
                key, separator, _ = args[0].partition("=")
                if key not in {"-C", "-c", "--git-dir", "--work-tree"}:
                    break
                args = args[1 if separator else 2:]
            if not args or args[0] != "push":
                continue
            _, args = command_options(args[1:], {"--repo", "--receive-pack", "--exec", "-o", "--push-option"})
            if len(args) < 2:
                continue
            for branch in args[1:]:
                if re.fullmatch(r"[A-Za-z0-9_./-]+", branch) and not branch_reference(branch):
                    missing.append(branch)
        elif words[0] == "gh":
            valued = {"-R", "--repo", "--hostname", "-H", "--head", "-F", "--body-file", "-t", "--title",
                      "-b", "--body", "-B", "--base", "-l", "--label", "-a", "--assignee", "-r", "--reviewer",
                      "--match-head-commit", "--interval", "-i", "--jq", "--json", "-q", "--template", "-T"}
            options, args = command_options(words[1:], valued | {"--remote"})
            if args[:2] == ["stack", "push"]:
                branches, _ = live_selectors(step)
                missing = [live["branch"] for live in branches if not branch_reference(live["branch"])]
                if missing:
                    raise Usage("step %s why needs a matching link or local-only path for %s" %
                                (step["id"], ", ".join(missing)))
                continue
            if len(args) < 2 or args[0] != "pr":
                continue
            repo = options.get("-R", options.get("--repo", state.get("repo")))
            selectors = {"checks", "checkout", "close", "comment", "diff", "edit", "lock", "merge", "ready",
                         "reopen", "review", "unlock", "update-branch", "view"}
            if args[1] in selectors and len(args) > 2 and args[2].isdigit():
                number = args[2]
                prefix = "/" + re.escape(repo) if repo else r"/[^/]+/[^/]+"
                if not any(re.fullmatch(prefix + r"/(?:pull|issues)/" + number, path) for path in links):
                    missing.append("PR " + number)
            head = options.get("-H", options.get("--head", ""))
            if re.fullmatch(r"[A-Za-z0-9-]+:[A-Za-z0-9_./-]+", head):
                owner, branch = head.split(":", 1)
                if not branch_reference(branch, owner):
                    missing.append(head)
        if missing:
            requirement = "matching link" if all(target.startswith("PR ") for target in missing) else "matching link or local-only path"
            raise Usage("step %s why needs a %s for %s" % (step["id"], requirement, ", ".join(missing)))


def check_commands(state):
    checker = sibling_script("check-commands.py")
    for step in state["steps"]:
        if step["kind"] != "command" or step["status"] != "open":
            continue
        lines = step["command"].splitlines()
        checkout = step.get("live", {}).get("checkout")
        for number, column, rule in checker["check_block"](list(enumerate(lines, 1)), checkout):
            raise Usage("step %s command %d:%d %s" % (step["id"], number, column, rule))
        check_previews(step, checker)
        check_targets(state, step)


def step_digest(step):
    return command_hash(json.dumps(step, sort_keys=True, ensure_ascii=False))


def live_selectors(step):
    live = step.get("live")
    if not isinstance(live, dict):
        raise Usage("step needs live selectors: " + step["id"])
    if "branches" in live:
        if not isinstance(live["branches"], list) or not live["branches"] or any(
                not isinstance(target, dict) for target in live["branches"]):
            raise Usage("live branches must be a nonempty list of branch selectors")
        branches = [dict(live, **target) for target in live["branches"]]
    else:
        branches = [live] if "branch" in live or not ("prs" in live or "issues" in live) else []
    for target in branches:
        branch_selector(target)
    items = []
    for field, collection in (("prs", "pulls"), ("issues", "issues")):
        numbers = live.get(field, [])
        if not isinstance(numbers, list) or any(type(number) is not int or number < 1 for number in numbers):
            raise Usage("live " + field + " must list positive numbers")
        items.extend((live.get("repo"), collection, number) for number in numbers)
    if items and not re.fullmatch(REPO, str(live.get("repo", ""))):
        raise Usage("live selectors need owner/repo")
    if not branches:
        expected = set(items)
        selected = set()
        for words in command_parts(step["command"]):
            if words[0] == "cd":
                continue
            options, args = command_options(words[1:], {"-R", "--repo", "-F", "--body-file"})
            if (words[0] != "gh" or len(args) != 3 or args[0] not in ("pr", "issue") or
                    args[1] not in ("edit", "comment") or not args[2].isdigit() or
                    not (options.get("-F") or options.get("--body-file"))):
                raise Usage("branchless live selectors require body-only PR or issue edits")
            selected.add((options.get("-R", options.get("--repo")),
                          "pulls" if args[0] == "pr" else "issues", int(args[2])))
        if not expected or selected != expected:
            raise Usage("body command differs from live PR or issue selectors")
    return branches, items


def branch_selector(live):
    for field in ("checkout", "remote", "branch", "repo", "head"):
        if not isinstance(live.get(field), str) or not live[field].strip():
            raise Usage("live selectors need " + field)
    if not Path(live["checkout"]).is_absolute() or not re.fullmatch(REPO, live["repo"]):
        raise Usage("live selectors need an absolute checkout and owner/repo")
    if not re.fullmatch(r"[A-Za-z0-9-]+:" + re.escape(live["branch"]), live["head"]):
        raise Usage("live head must be OWNER:BRANCH")
    if "remote_sha" not in live or (live["remote_sha"] is not None and
            not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", str(live["remote_sha"]))):
        raise Usage("live remote_sha must be a SHA or null for an absent branch")
    if not isinstance(live.get("files"), list) or not live["files"] or any(
            not isinstance(path, str) or not path or Path(path).is_absolute() for path in live["files"]):
        raise Usage("live files must name repository-relative changed files")
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", str(live.get("base", ""))):
        raise Usage("live base must be the branch-base commit SHA")
    checked = live.get("checked_prs", {})
    if not isinstance(checked, dict) or any(not re.fullmatch(r"[1-9][0-9]*", number) or
            not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", str(head)) for number, head in checked.items()):
        raise Usage("live checked_prs must map PR numbers to inspected head SHAs")
    if "pr" in live and (type(live["pr"]) is not int or live["pr"] < 1):
        raise Usage("live pr must be a positive number")
    return live


def render_record(state, output, md, content):
    record = dict(output=str(Path(output).resolve()), digest=command_hash(content),
                  markdown=md, url=state.get("url"), steps={})
    helper = None
    for step in state["steps"]:
        if step["status"] != "open" or step["kind"] != "command":
            continue
        entry = dict(digest=step_digest(step))
        if "live" in step:
            branches, _ = live_selectors(step)
            helper = helper or sibling_script("handback-state")
            try:
                local_shas = [
                    helper["sha"](helper["git"](live["checkout"], "rev-parse", "--verify",
                                               "refs/heads/" + live["branch"] + "^{commit}"))
                    for live in branches]
                if "branches" not in step["live"] and branches:
                    entry["local_sha"] = local_shas[0]
                else:
                    entry["local_shas"] = local_shas
            except helper["CheckError"] as error:
                raise Usage(str(error)) from error
        record["steps"][step["id"]] = entry
    return record


def checked_render(state, path):
    record = load(Path(path).with_suffix(".render.json"))
    if record["url"] != state.get("url") or record["digest"] != command_hash(read_source(record["output"])):
        raise Usage("page differs from latest render; render and publish again")
    return record


def publication(state, path, page):
    record = checked_render(state, path)
    if record["markdown"] or not state.get("url"):
        raise Usage("publication needs an HTML render and saved URL")
    if command_hash(read_source(page)) != record["digest"]:
        raise Usage("publication differs from latest render")
    Path(path).with_suffix(".published.json").write_text(
        json.dumps(dict(url=state["url"], digest=record["digest"])) + "\n", encoding="utf-8")


def pointer(state, path, sid):
    step = next((step for step in state["steps"] if step["id"] == sid), None)
    if step is None or step["kind"] != "command" or step["status"] != "open":
        raise Usage("pointer needs an open command step")
    check_commands(dict(state, steps=[step]))
    branches, items = live_selectors(step)
    record = checked_render(state, path)
    entry = record["steps"].get(sid, {})
    if entry.get("digest") != step_digest(step):
        raise Usage("step differs from latest render")
    if not record["markdown"]:
        saved = Path(path).with_suffix(".published.json")
        if not saved.exists() or load(saved) != dict(url=state.get("url"), digest=record["digest"]):
            raise Usage("latest render needs a matching publication record")
    helper = sibling_script("handback-state")
    try:
        local_shas = entry.get("local_shas", [entry.get("local_sha")])
        current = [check_branch_pointer(helper, step, live, local_shas[index])
                   for index, live in enumerate(branches)]
        if stack_remotes(step) and all(current):
            raise Usage("remote branches already at local SHA; drop the push")
        for repo, collection, number in items:
            if helper["github_item"](repo, collection, number) is None:
                raise Usage("selected %s %d no longer exists" % ("PR" if collection == "pulls" else "issue", number))
    except helper["CheckError"] as error:
        raise Usage("cannot check live state: " + str(error)) from error
    print("Step %d: %s - %s" % (step["num"], step["title"], state.get("url") or record["output"]))


def check_branch_pointer(helper, step, live, local_sha):
    branch = helper["branch_snapshot"](live["checkout"], live["remote"], live["branch"])
    if branch["local"] != local_sha:
        raise Usage("local branch moved; refresh this step before pointing to it")
    if branch["remote"] != live["remote_sha"]:
        raise Usage("remote branch moved; refresh the push and its lease")
    lexer = shlex.shlex(step["command"], posix=True, punctuation_chars=";&|")
    lexer.whitespace_split = True
    words = list(lexer)
    push = "git" in words and "push" in words
    stack = stack_remotes(step)
    create = "gh" in words and "pr" in words and "create" in words
    if push or stack:
        if push and branch["local"] == branch["remote"]:
            raise Usage("remote branch already at local SHA; drop the push")
        if (stack and any(remote != live["remote"] for remote in stack) or
                push and (live["remote"] not in words or live["branch"] not in words)):
            raise Usage("push command differs from live branch selectors")
        if push and branch["remote"] is not None:
            lease = "--force-with-lease=refs/heads/%s:%s" % (live["branch"], branch["remote"])
            if lease not in words:
                raise Usage("push needs the current remote SHA in its explicit lease")
    helper["git"](live["checkout"], "merge-base", "--is-ancestor", live["base"], branch["local"])
    since = helper["git"](live["checkout"], "show", "-s", "--format=%cI", live["base"])
    matches = helper["matching_prs"](live["repo"], live["files"] if create else (), live["head"], since)
    for match in matches:
        if match["same_branch"]:
            if create or match["state"] == "merged":
                raise Usage("PR already %s: %s; refresh the step" % (match["state"], match["url"]))
            if live.get("pr") != match["number"]:
                raise Usage("existing PR differs from live pr selector: " + match["url"])
        elif create and live.get("checked_prs", {}).get(str(match["number"])) != match["head"]:
            raise Usage("PR touches the same files: %s; check it before offering another PR" % match["url"])
    if live.get("pr") and not any(match["number"] == live["pr"] for match in matches):
        raise Usage("selected PR is no longer open for this branch")
    return branch["local"] == branch["remote"]


def stack_remotes(step):
    return [command_options(part[3:], {"--remote"})[0].get("--remote")
            for part in command_parts(step["command"]) if part[:3] == ["gh", "stack", "push"]]


def numbered_action(words):
    if words[:2] not in (["gh", "pr"], ["gh", "issue"]):
        return None
    options, args = command_options(words[2:], {"-R", "--repo", "--match-head-commit", "--reason"})
    repo = options.get("-R", options.get("--repo", ""))
    if len(args) != 2 or not re.fullmatch(r"[1-9][0-9]*", args[1]) or not re.fullmatch(REPO, repo):
        return None
    return (words[1], repo, args[1]), args[0]


def numbered_completion(helper, parts):
    target = numbered_action(parts[-1])
    if target is None:
        return None
    (kind, target_repo, number), action = target
    # A merge chain can skip its checks and approval once the same PR merges.
    if parts[:-1] and action != "merge":
        return None
    for part in parts[:-1]:
        prerequisite = numbered_action(part)
        if prerequisite == (target[0], "checks"):
            continue
        if prerequisite != (target[0], "review") or not {"--approve", "-a"}.intersection(part):
            return None
    if any(word.partition("=")[0] in {"--delete-branch", "-d", "--comment", "-c"} for word in parts[-1]):
        return None
    collection = "pulls" if kind == "pr" else "issues"
    row = helper["github_item"](target_repo, collection, number)
    if row is None or "pull_request" in row:
        return None
    merged = kind == "pr" and row.get("merged_at")
    if merged or (action == "close" and row.get("state") == "closed"):
        path = "pull" if kind == "pr" else "issues"
        return "%s https://github.com/%s/%s/%s" % ("Merged" if merged else "Closed", target_repo, path, number)
    return None


def push_targets(words, branches):
    if words[:3] == ["gh", "stack", "push"]:
        return all(words[3:] in (["--remote", live["remote"]], ["--remote=" + live["remote"]])
                   for live in branches)
    if words[:2] != ["git", "push"]:
        return False
    operands = [word for word in words[2:] if word not in ("-u", "--set-upstream") and
                not word.startswith("--force-with-lease=")]
    return operands == [branches[0]["remote"], *(live["branch"] for live in branches)] and all(
        live["remote"] == operands[0] for live in branches)


def created_pr(helper, live, words):
    options, _ = command_options(words, {"-R", "--repo", "-H", "--head", "-B", "--base"})
    repo = options.get("-R", options.get("--repo", live["repo"]))
    head = options.get("-H", options.get("--head", live["head"]))
    if ":" not in head:
        head = repo.split("/", 1)[0] + ":" + head
    if repo != live["repo"] or head != live["head"]:
        raise Usage("PR creation differs from live branch selectors")
    local = helper["git"](live["checkout"], "rev-parse", "--verify", "refs/heads/" + live["branch"] + "^{commit}")
    since = helper["git"](live["checkout"], "show", "-s", "--format=%cI", live["base"])
    matches = helper["matching_prs"](live["repo"], head=live["head"], since=since)
    base = options.get("-B", options.get("--base"))
    for match in matches:
        if match["head"] != local:
            continue
        if base:
            pr = helper["github_item"](live["repo"], "pulls", match["number"])
            if pr is None or pr["base"]["ref"] != base:
                continue
        return "%s %s" % ("Merged" if match["state"] == "merged" else "Opened", match["url"])
    return None


def branch_completion(helper, step, parts):
    create = parts[-1][:3] == ["gh", "pr", "create"]
    pushes = parts[:-1] if create else parts
    if len(pushes) > 1:
        return None, False
    branches, _ = live_selectors(step)
    if not branches or (pushes and not push_targets(pushes[0], branches)):
        return None, False
    if create:
        if len(branches) != 1:
            return None, False
        result = created_pr(helper, branches[0], parts[-1][3:])
        if result or not pushes:
            return result, False
    for live in branches:
        snapshot = helper["branch_snapshot"](live["checkout"], live["remote"], live["branch"])
        if snapshot["local"] != snapshot["remote"]:
            return None, False
    if create:
        return None, True
    return "Pushed " + ", ".join(live["branch"] for live in branches), False


def check_open_steps(state):
    helper = None
    finished = []
    for step in state["steps"]:
        if step["status"] != "open":
            continue
        label = "step %d (%s)" % (step["num"], step["id"])
        if step["kind"] == "decision":
            if isinstance(step.get("answer"), str) and step["answer"].strip():
                finished.append(label + " has a recorded answer; mark it done")
            continue
        parts = [part for part in command_parts(step["command"]) if part[0] != "cd"]
        if not parts:
            continue
        numbered = parts[-1][:3] in (["gh", "pr", "merge"], ["gh", "pr", "close"], ["gh", "issue", "close"])
        branch = "live" in step and (parts[0][:2] == ["git", "push"] or
                                    parts[0][:3] in (["gh", "stack", "push"], ["gh", "pr", "create"]))
        if not (numbered or branch):
            continue
        helper = helper or sibling_script("handback-state")
        try:
            if numbered:
                result, drop_push = numbered_completion(helper, parts), False
            else:
                result, drop_push = branch_completion(helper, step, parts)
            if result:
                finished.append("%s: %s; mark it done with a one-line result" % (label, result))
            elif drop_push:
                finished.append(label + " has already been pushed; remove the push and keep the PR creation")
        except Usage as error:
            raise Usage("%s: %s" % (label, error)) from error
        except (helper["CheckError"], ValueError, KeyError, TypeError, AttributeError) as error:
            print("handback-page: %s: cannot check live state: %s" % (label, error), file=sys.stderr)
    if finished:
        raise Usage("update open steps with finished work:\n" + "\n".join(finished))


def main():
    parser = Parser(description=__doc__, epilog=(
        'Publish HTML with capabilities {"db":{}}. Read takes DBDIR from ArtifactData list out_dir: '
        'ticks/, picks/ and notes/ hold doc-id.json bodies; a missing collection is empty. '
        'Ticks need bool done and string cmd, picks string option, notes string step and text. '
        'State after items have num/owner/title and an optional id to keep their number when promoted to steps. '
        'Sessions have session/owns/state; '
        'done and side_notes are lists of text. Decision replies map note ids to answers; '
        'optional notes map the same ids to quoted text for Markdown.'))
    subs = parser.add_subparsers(dest="action", required=True)
    render = subs.add_parser("render", help="render HTML, or Markdown with --md", description=(
        'Check stable ids and numbers against <state stem>.numbers.json beside the state, '
        'then save cumulative number reservations there after a successful render. '
        'Published states with url require ticks, picks, and notes readbacks no older than 15 minutes and all responses applied. '
        'Run read immediately before render; exit 2 lists responses to apply or asks for a new read. '
        'Every open decision needs scope single or set. A set needs items [{id, description}]: '
        'unique nonempty string ids and nonempty descriptions, shown openly before choices. '
        'Optional expected_count must be an integer equal to items length; displayed totals use that length. '
        'Inventory length is separate from short card limits. Finished history is exempt until reopened.'))
    render.add_argument("state")
    render.add_argument("-o", "--output", required=True)
    render.add_argument("--md", action="store_true")
    render.add_argument("--responses", metavar="DBDIR",
                        help="refuse open steps with current picks or ticks from read's response directory")
    check_open = subs.add_parser("check-open", help="report open steps whose work is already finished")
    check_open.add_argument("state")
    point = subs.add_parser("pointer", help="live-check a rendered push or PR step immediately before linking it",
                            description=__doc__)
    point.add_argument("state")
    point.add_argument("step", metavar="STEP_ID")
    published = subs.add_parser("published", help="record an HTML publication from its downloaded page")
    published.add_argument("state")
    published.add_argument("page", help="HTML read back from the published page")
    read = subs.add_parser("read", help="save readback and report commands, picks, and unanswered notes", description=(
        'Save per-collection UTC read_at and responses in <state stem>.readback.json beside the state. '
        'DBDIR replaces each present collection; create empty collection directories after empty list results. '
        'JSON-lines files merge incremental query output (id, data, updatedAt); --replace uses unfiltered queries. '
        'Render requires open commands with matching ticks to be done, decisions with picks to be done with '
        'an answer or carry seen_pick {option, at}, and notes to have replies.'))
    read.add_argument("state")
    read.add_argument("sources", nargs="+", metavar="SOURCE",
                      help="DBDIR, or JSON-lines files named ticks.jsonl, picks.jsonl, and notes.jsonl")
    read.add_argument("--collection", choices=("ticks", "picks", "notes"),
                      help="collection for a single JSON-lines file; incremental reads retain earlier responses")
    read.add_argument("--replace", action="store_true",
                      help="replace supplied collections from unfiltered queries, including deletions")
    jury = subs.add_parser("jury", help="convert jury replies into a draft state", description=(
        'Populate roster-only decisions from the opening PICK/REASON block. '
        'Use jury.label for source labels, or null for one bare question. '
        'Put the exact question on each card and full replies in the appendix; render separately.'))
    jury.add_argument("state", metavar="CARD.json")
    jury.add_argument("--question", required=True, metavar="QUESTION.txt")
    jury.add_argument("--sentinel", required=True, help="required last nonblank line of a complete reply")
    jury.add_argument("--reply", action="append", default=[], metavar="juror=/absolute/path/reply.txt",
                      help="repeat once per roster juror that replied")
    jury.add_argument("--failed", action="append", default=[], metavar="juror=/absolute/path/failure.txt",
                      help="repeat once per roster juror whose command failed")
    jury.add_argument("-o", "--output", required=True, metavar="STATE.json")
    args = parser.parse_args()
    try:
        state = load(args.state)
        if args.action == "jury":
            convert_jury(state, args)
            return 0
        validate(state, render=args.action == "render")
        if args.action == "check-open":
            check_open_steps(state)
            return 0
        if args.action == "render":
            validate_decision_scopes(state)
            validate_short_decisions(state)
            validate_reference_links(state)
        if args.action == "pointer":
            pointer(state, args.state, args.step)
            return 0
        if args.action == "published":
            publication(state, args.state, args.page)
            return 0
        if args.action == "read":
            print(readback(state, args.state, args.sources, args.collection, args.replace), end="")
        else:
            check_readback(state, args.state)
            if args.responses is not None:
                if not args.responses.strip():
                    raise Usage("--responses must name a response directory")
                db = Path(args.responses)
                if not db.is_dir():
                    raise Usage(str(db) + " must be a response directory")
                responses = {name: collection(db, name) for name in ("ticks", "picks", "notes")}
                unsettled = [step["id"] for step, answered, _ in response_rows(state, responses)
                             if step["status"] == "open" and answered]
                if unsettled:
                    raise Usage("settle responses before rendering: " + ", ".join(unsettled))
            check_commands(state)
            check_open_steps(state)
            snapshot = Path(args.state).with_suffix(".numbers.json")
            numbers = step_numbers(state, load(snapshot) if snapshot.exists() else {})
            now = state["now"]
            # A state with no marker may carry a hand-written count, which the renderer keeps.
            if any("waiting" in step for step in state["steps"]):
                now = re.sub(r"^\d+ decisions? waiting for your ruling; ", "", now)
            if re.fullmatch(r"Work done; \d+ rulings? open for optional review", now):
                now = "Review the open steps." if any(open_entries(state)) else "Done, nothing left for you"
            held = sum(waiting(step) for step in state["steps"])
            state["now"] = ("%d %s waiting for your ruling; %s" % (held, "decision" if held == 1 else "decisions", now)
                            if held else now)
            content = render_md(state) if args.md else render_html(state)
            record = render_record(state, args.output, args.md, content)
            Path(args.output).write_text(content, encoding="utf-8")
            Path(args.state).with_suffix(".render.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            snapshot.write_text(json.dumps(numbers, indent=2) + "\n", encoding="utf-8")
    except (Usage, OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        print("handback-page: " + str(error), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
