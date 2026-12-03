#!/usr/bin/env python3
"""Check fenced shell commands in a Markdown draft.

Print LINE:COL rule for each hit, with positions starting at 1.
Exit 0: clean or no shell blocks; 1: hits; 2: bad arguments or unreadable input.
This checks command formatting, not shell syntax or command safety.
"""

import argparse
from pathlib import Path
import re
import shlex
import sys


FENCE = re.compile(r"^\s*(`{3,}|~{3,})([^\r\n]*)$")
SHELLS = {"bash", "sh", "shell", "zsh", "ksh"}
TOKEN = re.compile(r'''(?:[^\s'"\\;&|{}()<>]|\\.|'[^']*'|"(?:\\.|[^"\\])*")+|&&|\|[|&]|[;&|{}()<>]''')


def shell_blocks(source):
    fence, shell, lines = None, False, []
    for number, line in enumerate(source.splitlines(), 1):
        match = FENCE.fullmatch(line)
        if fence is None:
            if match:
                fence = match[1]
                shell = match[2].strip() in SHELLS
                lines = []
        elif match and match[1][0] == fence[0] and len(match[1]) >= len(fence) and not match[2].strip():
            if shell:
                yield lines
            fence = None
        else:
            lines.append((number, line))
    if fence is not None and shell:
        yield lines


def absolute(raw, tilde=False):
    try:
        value = shlex.split(raw)
    except ValueError:
        return False
    return len(value) == 1 and (value[0].startswith("/") or (tilde and raw.startswith("~/")))


def logged_pipe(line):
    match = re.fullmatch(r"\s*}\s+2>&1\s*\|\s*tee\s+(.+?)\s*", line)
    return bool(match and TOKEN.fullmatch(match[1]) and absolute(match[1], tilde=True))


def transfers(tokens):
    words = [token[0] for token in tokens]
    for index, word in enumerate(words):
        if word != "git":
            continue
        index += 1
        while index < len(words) and words[index].startswith("-"):
            option = words[index]
            index += 2 if option in ("-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env") else 1
        if index < len(words) and words[index] in ("push", "fetch", "pull"):
            return True
    return False


def unquoted_single(line, hide_double=False):
    result = []
    single = double = False
    escaped = False
    for char in line:
        if escaped:
            result.append(" " if single else char)
            escaped = False
        elif char == "\\" and not single:
            result.append(" ")
            escaped = True
        elif char == "#" and not single and not double and (not result or line[len(result) - 1].isspace()):
            break
        elif char == "'" and not double:
            single = not single
            result.append(" ")
        else:
            if char == '"' and not single:
                double = not double
            result.append(" " if single or (hide_double and (double or char == '"')) else char)
    return "".join(result)


def check_line(line, final):
    hits = []
    if len(line) >= 200:
        hits.append((200, "line-length"))
    if line.rstrip().endswith("\\"):
        hits.append((len(line.rstrip()), "trailing-backslash"))
    if line.strip() and not final and not line.rstrip().endswith(("&&", ";", "|", "{")):
        hits.append((len(line.rstrip()), "joined-paste"))
    visible = unquoted_single(line)
    unquoted = unquoted_single(line, hide_double=True)
    expansion = re.search(r"\$(?=[A-Za-z_0-9{(])|`", visible) or re.search(r"[*?]|\[(?!\[?\s)", unquoted)
    if expansion:
        hits.append((expansion.start() + 1, "shell-expansion"))
    function = re.search(r"(?<![\w-])(?:[A-Za-z_][\w-]*\s*\(\s*\)|function\s+[A-Za-z_][\w-]*)", unquoted)
    if function:
        hits.append((function.start() + 1, "shell-function"))
    tokens = list(TOKEN.finditer(line))
    command = True
    for index, token in enumerate(tokens):
        raw = token[0]
        if raw.startswith("#") and (token.start() == 0 or line[token.start() - 1].isspace()):
            break
        if raw == "&" and not (token.start() and line[token.start() - 1] in "><") and not line[token.end():].startswith(">"):
            hits.append((token.start() + 1, "background-command"))
        if command and visible[token.start():token.end()].strip('"') in {"nohup", "screen", "tmux", "setsid", "disown"}:
            hits.append((token.start() + 1, "background-command"))
        command = raw in ("&&", ";", "|", "||", "|&", "{", "}")
        if raw in ("|", "||", "|&") and not logged_pipe(line):
            hits.extend((token.start() + offset + 1, "pipe") for offset in range(raw.count("|")))
        if raw in ("-F", "--body-file"):
            path = tokens[index + 1] if index + 1 < len(tokens) else token
            body = path[0]
            if raw == "-F" and any(a[0] == "gh" and b[0] == "api" for a, b in zip(tokens, tokens[1:])):
                field = shlex.split(body)
                if len(field) == 1 and "=" in field[0]:
                    value = field[0].split("=", 1)[1]
                    if not value.startswith("@"):
                        continue
                    body = shlex.quote(value[1:])
            if path is token or not absolute(body, tilde=True):
                hits.append((path.start() + 1, "body-file-absolute"))
        elif raw.startswith("--body-file="):
            path = raw[len("--body-file="):]
            if not absolute(path):
                hits.append((token.start() + len("--body-file=") + 1, "body-file-absolute"))
    if transfers(tokens) and "github.com" in line:
        hits.append((line.index("github.com") + 1, "named-remote"))
    return sorted(hits)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("draft", metavar="DRAFT.md")
    args = parser.parse_args()
    try:
        source = Path(args.draft).read_text(encoding="utf-8")
    except (OSError, UnicodeError) as error:
        print("check-commands: cannot read %s: %s" % (args.draft, error), file=sys.stderr)
        return 2
    found = False
    for block in shell_blocks(source):
        nonblank = [number for number, line in block if line.strip()]
        for number, line in block:
            for column, rule in check_line(line, not nonblank or number == nonblank[-1]):
                print("%d:%d %s" % (number, column, rule))
                found = True
    return int(found)


if __name__ == "__main__":
    sys.exit(main())
