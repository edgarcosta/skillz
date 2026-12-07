#!/usr/bin/env python3
"""Check fenced shell commands in a Markdown draft.

Print LINE:COL rule for each hit, with positions starting at 1.
Exit 0: clean or no shell blocks; 1: hits; 2: bad arguments or unreadable input.
This checks command formatting, not shell syntax or command safety.
"""

import argparse
import os
from pathlib import Path
import re
import shlex
import sys


FENCE = re.compile(r"^\s*(`{3,}|~{3,})([^\r\n]*)$")
SHELLS = {"bash", "sh", "shell", "zsh", "ksh"}
TOKEN = re.compile(r'''(?:[^\s'"\\;&|{}()<>]|\\.|'[^']*'|"(?:\\.|[^"\\])*")+|\{[A-Za-z_][A-Za-z_0-9]*\}(?=[<>])|&&|\|[|&]|[;&|{}()<>]''')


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
    expansion = re.search(r"\$(?=[A-Za-z_0-9{(@*])|`", visible) or re.search(r"[*?]|\[(?!\[?\s)", unquoted)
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
        if command and raw == "set" and index + 1 < len(tokens) and tokens[index + 1][0] == "--":
            hits.append((token.start() + 1, "positional-parameters"))
        command = raw in ("&&", ";", "|", "||", "|&", "{", "}")
        if raw in ("|", "||", "|&") and not logged_pipe(line):
            hits.extend((token.start() + offset + 1, "pipe") for offset in range(raw.count("|")))
    if transfers(tokens) and "github.com" in line:
        hits.append((line.index("github.com") + 1, "named-remote"))
    return sorted(hits)


BODY_FLAGS = (("-F", "--body-file", "--input"), ("-b", "--body"))
POSTING_COMMANDS = {("pr", action): BODY_FLAGS for action in ("create", "edit", "comment", "review")} | {
    ("issue", action): BODY_FLAGS for action in ("create", "edit", "comment")}
POSTING_COMMANDS[("api",)] = (("--input",), ())
POSTING_COMMANDS[("release", "create")] = (BODY_FLAGS[0] + ("--notes-file",), BODY_FLAGS[1] + ("-n", "--notes"))
SEPARATORS = {"&&", "||", ";", "|", "|&", "{", "}", "(", ")", "&"}


def shell_commands(block):
    words = []
    for number, line in block:
        for token in TOKEN.finditer(line):
            raw = token[0]
            if raw.startswith("#") and (token.start() == 0 or line[token.start() - 1].isspace()):
                break
            if raw in SEPARATORS:
                yield words, raw
                words = []
            else:
                words.append((raw, number, token.start() + 1))
        if words:
            yield words, "\n"
            words = []


def posting_arguments(words):
    values = [shlex.split(word[0])[0] for word in words]
    name = ("api",) if values[:2] == ["gh", "api"] else tuple(values[1:3])
    posting = values[0] == "gh" and name in POSTING_COMMANDS
    files, inline = POSTING_COMMANDS[name] if posting else (("-F", "--body-file"), ())
    index = 1
    while index < len(words):
        raw, number, column = words[index]
        word = values[index]
        flag, equal, value = word.partition("=")
        if posting and word.startswith(("-F", "-b", "-n", "-f")):
            flag, value = word[:2], word[2:].removeprefix("=")
        if flag not in files + inline + (("-f", "--raw-field", "-F", "--field") if posting and name == ("api",) else ()):
            index += 1
            continue
        attached = bool(equal or value)
        path_raw = raw[len(flag):].removeprefix("=") if attached else ""
        if attached:
            column += len(raw) - len(path_raw)
            if path_raw.startswith("~/"):
                path_raw = shlex.quote(path_raw)
        if (not attached or (not value and words[index + 1:index + 2] and words[index + 1][0] in ("<", ">"))) and index + 1 < len(words):
            index += 1
            value = values[index]
            path_raw, number, column = words[index]
        if posting and flag in inline:
            yield number, column, "", False, "inline body"
        elif posting and name == ("api",) and flag in ("-f", "--raw-field", "-F", "--field"):
            key, separator, field = value.partition("=")
            if separator and key == "body" and (flag in ("-f", "--raw-field") or not field.startswith("@")):
                yield number, column, "", False, "inline body"
            elif flag in ("-F", "--field") and separator and field.startswith("@"):
                yield number, column, field[1:], True, shlex.quote(field[1:])
        elif flag in files:
            yield number, column, value, posting, path_raw
        index += 1


GH_CREATE_VALUE_FLAGS = {
    "-R", "--repo", "-a", "--assignee", "--attach", "-B", "--base", "-b", "--body",
    "-F", "--body-file", "-H", "--head", "-l", "--label", "-m", "--milestone",
    "-p", "--project", "--recover", "-r", "--reviewer", "-T", "--template", "-t", "--title",
}


def script_file_hits(words, values):
    index = 0
    while index < len(values):
        word = values[index]
        if word in {"if", "then", "else", "elif", "do", "!"} or re.match(r"^[A-Za-z_][A-Za-z_0-9]*=", word):
            index += 1
        elif os.path.basename(word) == "env":
            index += 1
            while index < len(values) and values[index].startswith("-"):
                flag = values[index]
                index += 1
                if flag == "--":
                    break
                if flag in {"-u", "--unset", "-C", "--chdir"}:
                    index += 1
        else:
            break
    if index >= len(values):
        return []
    script = values[index]
    if os.path.basename(script) in {"bash", "sh", "zsh", "ksh", "source", "."}:
        arguments = iter(values[index + 1:])
        script = ""
        for argument in arguments:
            if argument == "--":
                argument = next(arguments, "")
            elif argument.startswith("-"):
                if not argument.startswith("--"):
                    if "c" in argument:
                        return []
                    if argument.endswith(("o", "O")):
                        next(arguments, None)
                continue
            script = argument
            break
    elif not script.endswith(".sh"):
        return []
    if not script or ".tests" in Path(os.path.normpath(script)).parts:
        return []
    return [(words[index][1], words[index][2], "script-file: hand back the commands themselves")]


def gh_web_flags(words, values):
    if values[:3] != ["gh", "pr", "create"]:
        return []
    flags = {}
    arguments = iter(zip(words[3:], values[3:]))
    for (_, number, column), word in arguments:
        if word == "--":
            break
        flag, equal, value = word.partition("=")
        if word.startswith("-") and not word.startswith("--"):
            flag, value = word[:2], word[2:].removeprefix("=")
        if flag in GH_CREATE_VALUE_FLAGS and not (equal or value):
            value = next(arguments, (None, ""))[1]
        flag = {"-w": "--web", "-d": "--draft", "-e": "--editor", "-r": "--reviewer"}.get(flag, flag)
        active = value not in ("0", "f", "F", "false", "False", "FALSE")
        if flag == "--reviewer":
            active = bool(value)
        elif flag in ("--no-maintainer-edit", "--attach"):
            active = True
        flags[flag] = (active, number, column)
    if not flags.get("--web", (False,))[0]:
        return []
    return [(number, column, "gh-pr-create-web-flags")
            for flag, (active, number, column) in flags.items()
            if active and flag in {"--draft", "--reviewer", "--no-maintainer-edit", "--editor", "--dry-run", "--attach"}]


def posting_files(block):
    paths, hits, inline = [], [], []
    directory = None
    ambiguous = False
    unsupported = False
    for words, separator in shell_commands(block):
        if separator in ("(", ")", "||", "|", "|&", "&"):
            ambiguous = unsupported = True
        if not words:
            continue
        try:
            values = [shlex.split(word[0])[0] for word in words]
        except (ValueError, IndexError):
            ambiguous = True
            continue
        hits.extend(script_file_hits(words, values))
        hits.extend(gh_web_flags(words, values))
        command = values[0]
        if command in ("if", "then", "else", "elif", "fi", "for", "while", "until", "case", "esac", "do", "done"):
            ambiguous = unsupported = True
        if command == "cd":
            if len(words) == 2 and separator == "&&" and absolute(words[1][0]) and not re.search(r"[$`\\]", words[1][0]):
                directory = os.path.realpath(os.path.normpath(values[1]))
                ambiguous = unsupported
            else:
                ambiguous = unsupported = True
        elif command in ("pushd", "popd", "eval", "source", ".", "command", "builtin", "env") or (
                "=" in command and any(v in ("cd", "pushd", "popd") for v in values[1:])):
            ambiguous = unsupported = True
        executable = 1 if command in ("command", "builtin") else 0
        if values[executable:executable + 1] == ["exec"] and any(word[0] in ("<", ">") for word in words):
            hits.append((words[executable][1], words[executable][2], "exec-redirection"))
        for number, column, path, preview, raw in posting_arguments(words):
            if raw == "inline body":
                inline.append((number, column))
                continue
            if path in ("-", "<", ">") or path.startswith(("/dev/", "/proc/", "<(", ">(")):
                hits.append((number, column, "posting-file-path"))
                continue
            if ambiguous and not absolute(raw, tilde=True):
                hits.append((number, column, "posting-shell-state"))
                continue
            if not path or (not absolute(raw, tilde=True) and (directory is None or path.startswith(("~", "$")))):
                hits.append((number, column, "body-file-absolute"))
                continue
            resolved = os.path.realpath(os.path.join(directory or "/", os.path.expanduser(path) if raw.startswith("~/") else path))
            if any(resolved == root or resolved.startswith(root + "/") for root in ("/dev", "/proc")):
                hits.append((number, column, "posting-file-path"))
                continue
            paths.append((number, column, resolved, preview))
        if directory is not None and separator != "&&":
            ambiguous = True
    return paths, hits, inline


def check_block(block):
    nonblank = [number for number, line in block if line.strip()]
    hits = [(number, column, rule) for number, line in block
            for column, rule in check_line(line, not nonblank or number == nonblank[-1])]
    hits.extend(posting_files(block)[1])
    return sorted(set(hits))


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
        for number, column, rule in check_block(block):
            print("%d:%d %s" % (number, column, rule))
            found = True
    return int(found)


if __name__ == "__main__":
    sys.exit(main())
