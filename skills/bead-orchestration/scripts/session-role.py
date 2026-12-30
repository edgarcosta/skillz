#!/usr/bin/env python3
"""Mark an orchestrator session and check Claude Code PreToolUse inputs.

mark --session ID --root PROJECT --brief-dir DIR --run-dir DIR registers an
immutable session scope. Both directories must be excluded within PROJECT.
Use the current harness session ID, never a work bead's orch:active label.
check reads hook JSON on stdin; allowed operations emit nothing, preserving
the harness's normal permissions. Refusals emit a PreToolUse deny decision.
Exit 0: checked or registered. Exit 2: invalid registration or hook input.
"""

import argparse
import json
import math
from pathlib import Path
import re
import shlex
import subprocess
import sys


IDENTIFIER = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]*\Z')
SESSION = re.compile(r'[A-Za-z0-9_-]+\Z')
SCRIPTS = Path(__file__).resolve().parent
BD_FLAGS = {
    'prime': (set(), set()),
    'memories': (set(), set()),
    'remember': (set(), {'--key'}),
    'show': ({'--json'}, set()),
    'list': ({'--json', '--all'}, {'--parent', '--label', '--limit', '--status'}),
    'ready': ({'--json'}, {'--parent', '--limit'}),
    'update': ({'--claim'}, {'--notes', '--append-notes', '--status', '--add-label', '--remove-label',
                            '--assignee', '--acceptance', '--title', '--priority'}),
    'create': (set(), {'--parent', '--acceptance', '--labels', '-l', '--assignee', '-a',
                       '--description', '--type', '--title', '--priority'}),
    'close': (set(), {'--reason'}),
    'reopen': (set(), {'--reason'}),
}


def marker(session):
    if not isinstance(session, str) or not SESSION.fullmatch(session):
        raise ValueError('expected the harness session ID')
    return Path.home() / '.cache/bead-orchestration/sessions' / (session + '.json')


def within(path, directory):
    return path != directory and directory in path.parents


def resolved(value, root):
    path = Path(value)
    return (path if path.is_absolute() else root / path).resolve()


def register(args):
    root = Path(args.root).resolve(strict=True)
    if Path.cwd().resolve() != root:
        raise ValueError('root must be the session working directory')
    scope = {'session_id': args.session, 'root': str(root)}
    for key in ('brief_dir', 'run_dir'):
        path = resolved(getattr(args, key), root)
        if not within(path, root):
            raise ValueError('brief and run directories must be inside the project')
        check = subprocess.run(['git', 'check-ignore', '-q', str(path / 'scope-probe')], cwd=root)
        if check.returncode != 0:
            raise ValueError('brief and run directories must be excluded from git')
        scope[key] = str(path)
    if within(Path(scope['brief_dir']), Path(scope['run_dir'])) or within(
            Path(scope['run_dir']), Path(scope['brief_dir'])) or scope['run_dir'] == scope['brief_dir']:
        raise ValueError('brief and run directories must be separate')
    destination = marker(args.session)
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with destination.open('x', encoding='utf-8') as output:
            json.dump(scope, output)
    except FileExistsError:
        if json.loads(destination.read_text()) != scope:
            raise ValueError('session scope is already registered; delegate changes to a worker')


def brief(path, scope):
    return within(path, Path(scope['brief_dir'])) and path.suffix in ('.md', '.txt')


def report(path, scope):
    return path.parent == Path(scope['run_dir']) and path.suffix in ('.summary', '.exit')


def bead_command(words):
    if len(words) == 5 and words[1] == 'dep' and words[2] in ('add', 'remove'):
        return all(IDENTIFIER.fullmatch(word) for word in words[3:])
    if len(words) < 2 or words[1] not in BD_FLAGS:
        return False
    flags, valued = BD_FLAGS[words[1]]
    positionals = []
    seen = set()
    index = 2
    while index < len(words):
        word = words[index]
        if word in seen:
            return False
        if word in flags or word in valued:
            seen.add(word)
        if word in flags:
            index += 1
        elif word in valued and index + 1 < len(words):
            value = words[index + 1]
            if value.startswith('-') or not value:
                return False
            if word == '--limit' and (not value.isdigit() or not (0 if words[1] == 'list' else 1) <= int(value) <= 100):
                return False
            if word == '--key' and not IDENTIFIER.fullmatch(value):
                return False
            index += 2
        elif word.startswith('-'):
            return False
        else:
            positionals.append(word)
            index += 1
    if words[1] == 'create':
        return len(positionals) <= 1
    if words[1] == 'remember':
        return len(positionals) == 1 and bool(positionals[0])
    if words[1] in ('prime', 'ready', 'list'):
        return not positionals
    return len(positionals) == 1 and bool(IDENTIFIER.fullmatch(positionals[0]))


def literal_command(command):
    quote = None
    for char in command:
        if char == quote:
            quote = None
        elif quote == "'":
            continue
        elif char in '$`\\\n\r':
            return False
        elif quote is None and char in '\'"':
            quote = char
        elif quote is None and char in ';&|<>(){}#*?!~[]':
            return False
    return quote is None


def control_path(value, scope, output=False):
    path = Path(value)
    if not path.is_absolute():
        return False
    path = path.resolve()
    directories = [Path(scope['run_dir'])]
    if not output:
        directories.append(Path(scope['brief_dir']))
    return any(within(path, directory) for directory in directories)


def control_report(value, scope):
    path = Path(value)
    return (control_path(value, scope, output=True)
            and path.suffix in ('.out', '.err', '.json', '.md', '.tsv'))


def skill_reference(value):
    path = Path(value)
    return (path.is_absolute() and within(path.resolve(), SCRIPTS.parent.parent)
            and path.suffix == '.md' and path.resolve().is_file())


def options(words, validators, required=(), repeated=()):
    seen = set()
    index = 0
    while index < len(words):
        flag = words[index]
        if flag not in validators or (flag in seen and flag not in repeated):
            return False
        seen.add(flag)
        validator = validators[flag]
        if validator is None:
            index += 1
        else:
            if index + 1 >= len(words) or not validator(words[index + 1]):
                return False
            index += 2
    return set(required) <= seen


def positive_seconds(value):
    try:
        number = float(value)
    except ValueError:
        return False
    return math.isfinite(number) and number > 0


def control_operation(words, data, scope, session, run_environment=None):
    token = lambda value: bool(IDENTIFIER.fullmatch(value))
    source = lambda value: control_path(value, scope)
    output = lambda value: control_path(value, scope, output=True)
    family = lambda value: value in ('anthropic', 'openai', 'google')
    positive_integer = lambda value: value.isdigit() and int(value) > 0
    if words[0] == 'date':
        return words[1:] in (['-u'], ['-u', '+%Y-%m-%dT%H:%M:%SZ'])
    if words[0] == 'cat':
        return len(words) == 2 and (skill_reference(words[1]) or control_report(words[1], scope)
                                  or (Path(words[1]).is_absolute() and brief(resolved(words[1], Path(scope['root'])), scope)))
    if words[0] == 'fleet-pick':
        lanes = ('jury.sol', 'jury.astra', 'jury.fable', 'jury.opus', 'jury.gemini',
                 'review', 'math-review', 'loop.judge', 'audit.compliance-1', 'audit.compliance-2',
                 'audit.diff-first', 'audit.correctness', 'audit.correctness-quick')
        if (words.count('--lane') + words.count('--validator-of') != 1
                or ('--validator-of' in words and '--family' in words)):
            return False
        return options(words[1:], {'--lane': lambda value: value in lanes,
            '--json': None, '--wave': token, '--family': family,
            '--retry': source, '--validator-of': token}, ('--json', '--wave'))
    if words[0] == 'fleet-jury':
        arguments = words[1:]
        if arguments[:1] == ['--yolo']:
            arguments = arguments[1:]
        lanes = []
        while arguments and not arguments[-1].startswith('--') and '=' in arguments[-1]:
            lanes.append(arguments.pop())
        names = set()
        for lane in lanes:
            match = re.fullmatch(r'([A-Za-z0-9][A-Za-z0-9_.-]*)=([A-Za-z][A-Za-z0-9_-]*):([A-Za-z0-9][A-Za-z0-9_.-]*)', lane)
            if not match or match[1] in names:
                return False
            names.add(match[1])
        return (1 <= len(lanes) <= 5 and data.get('run_in_background') is True
                and options(arguments, {'--brief': source, '--out': output, '--wave': token},
                            ('--brief', '--out', '--wave')))
    if words[0] == 'decision-review':
        if len(words) < 3 or words[1] not in ('verdict', 'record') or not token(words[2]):
            return False
        reply = lambda value: '=' in value and token(value.split('=', 1)[0]) and source(value.split('=', 1)[1])
        validators = {'--ruling': source, '--question': source, '--card': source, '--check': source,
            '--sentinel': lambda value: bool(value) and not value.startswith('-'),
            '--reply': reply, '--failed': reply, '--tie-break': token,
            '--authority': lambda value: value in ('delegated', 'split-grant', 'advisory'),
            '--authority-text': lambda value: bool(value) and not value.startswith('-'),
            '--authority-at': lambda value: bool(re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', value))}
        required = ()
        if words[1] == 'record':
            validators['--label'] = lambda value: bool(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]*', value))
            required = ('--ruling', '--label')
        return options(words[3:], validators, required, ('--reply', '--failed'))
    if len(words) < 4 or words[:2] != ['python3', '-B']:
        return False
    script = Path(words[2])
    if not script.is_absolute() or not script.resolve().is_file():
        return False
    script = script.resolve()
    args = words[3:]
    skills = SCRIPTS.parent.parent
    if script == SCRIPTS / 'runs.py':
        if args[0] == 'record':
            return run_environment in ('worker', 'queue') and len(args) == 2 and token(args[1])
        if run_environment == 'worker':
            if args[0] == 'unread':
                return len(args) == 1
            if len(args) < 2 or not token(args[1]):
                return False
            if args[0] == 'wait':
                return len(args) == 2 and data.get('run_in_background') is True
            text = lambda value: bool(value) and not value.startswith('-')
            return args[0] == 'inspect' and options(args[2:], {
                '--effects': text, '--remaining-work': text},
                ('--effects', '--remaining-work') if len(args) > 2 else ())
        if run_environment != 'queue':
            return False
        if args[0] == 'mark':
            return len(args) == 3 and args[1] == session and token(args[2])
        if args[0] == 'ready':
            return options(args[1:], {'--parent': token, '--deadline': positive_seconds,
                                     '--max-live': positive_integer})
        return (args[0] == 'hold' and len(args) >= 2 and token(args[1])
                and options(args[2:], {'--by': token}, ('--by',)))
    if script == skills / 'handback-tracker/scripts/handback-page.py':
        if len(args) != 3 or args[0] != 'read' or not output(args[2]):
            return False
        path = Path(args[1])
        return (path.is_absolute() and path.suffix == '.json'
                and within(path.resolve(), Path(scope['root']) / 'docs/superpowers'))
    if script == skills / 'review-protocol/scripts/review-run.py':
        if args[0] == 'new':
            return len(args) == 4 and token(args[1]) and args[2] == '--root' and output(args[3])
        if len(args) < 2 or not output(args[1]):
            return False
        if args[0] == 'log':
            return (len(args) >= 4 and args[2] in ('limit', 'gap', 'note')
                    and all(value and not value.startswith('-') for value in args[3:]))
        return (args[0] == 'should-stop' and options(args[2:], {
            '--min-severity': lambda value: value in ('low', 'medium', 'high')}))
    if script == skills / 'jury/scripts/jury-question.py':
        if args[0] == 'verify':
            paths = [arg for arg in args[1:] if arg != '--capped']
            return args.count('--capped') <= 1 and len(paths) == 2 and all(source(arg) for arg in paths)
        if len(args) < 2 or not source(args[1]):
            return False
        if args[0] not in ('brief', 'record'):
            return False
        validators = {'-o': output, '--label': token}
        required = ['-o']
        if args[0] == 'record':
            validators.update({'--author-family': family, '--reader-family': family, '--reply': source})
            required.extend(('--author-family', '--reader-family', '--reply'))
        return options(args[2:], validators, required, ('--label',))
    return False


def shell_operation(data, scope, session):
    command = data.get('command', '')
    if not isinstance(command, str) or not literal_command(command):
        return False
    words = shlex.split(command)
    if not words:
        return False
    root = Path(scope['root'])
    if control_operation(words, data, scope, session):
        return True
    if words[0] == 'bd':
        return bead_command(words)
    if words[0] == 'bead-notes':
        return (len(words) == 4 and bool(IDENTIFIER.fullmatch(words[1]))
                and words[2] in ('--append-notes', '--notes')
                and bool(words[3]) and not words[3].startswith('-'))
    if words[:3] == ['head', '-n', '6'] and len(words) == 4:
        return Path(words[3]).is_absolute() and report(resolved(words[3], root), scope)
    if words[0] == 'sleep' and len(words) == 2 and words[1].isdigit():
        return 1 <= int(words[1]) <= 60 and data.get('run_in_background') is True
    environment = {}
    while words and '=' in words[0]:
        key, value = words.pop(0).split('=', 1)
        if key not in ('ORCH_WORKTREE', 'ORCH_RUN_DIR') or key in environment:
            return False
        environment[key] = value
    if (set(environment) == {'ORCH_RUN_DIR'} and environment['ORCH_RUN_DIR'] == scope['run_dir']
            and words[:2] == ['python3', '-B'] and len(words) >= 4
            and Path(words[2]).resolve() == SCRIPTS / 'runs.py'):
        return control_operation(words, data, scope, session, run_environment='queue')
    if set(environment) != {'ORCH_WORKTREE', 'ORCH_RUN_DIR'}:
        return False
    worktree = Path(environment['ORCH_WORKTREE'])
    if not worktree.is_absolute() or not within(worktree.resolve(), root / '_worktrees'):
        return False
    if environment['ORCH_RUN_DIR'] != scope['run_dir'] or len(words) < 3:
        return False
    if words[:2] == ['python3', '-B']:
        return control_operation(words, data, scope, session, run_environment='worker')
    if words[0] != 'bash':
        return False
    script = Path(words[1])
    if not script.is_absolute():
        return False
    script = script.resolve()
    arguments = words[2:]
    if script == SCRIPTS / 'result.sh':
        return len(arguments) <= 20 and all(IDENTIFIER.fullmatch(arg) for arg in arguments)
    if script != SCRIPTS / 'dispatch.sh' or data.get('run_in_background') is not True:
        return False
    families = []
    index = 0
    while index < len(arguments):
        if arguments[index] in ('--author-family', '--reviewed-family'):
            families.extend(arguments[index:index + 2])
            del arguments[index:index + 2]
        else:
            index += 1
    index = 0
    while index < len(arguments) and arguments[index].startswith('-'):
        index += 2 if arguments[index] in ('--small-round-kind', '--force', '--max-live') else 1
    flags, arguments = arguments[:index], arguments[index:]
    family = lambda value: value in ('openai', 'anthropic', 'google')
    return (options(flags + families, {'--yolo': None, '--small-round': None, '--read-only': None, '--review': None,
                           '--max-live': lambda value: value.isdigit() and int(value) > 0,
                           '--force': lambda value: bool(value) and not value.startswith('-'),
                           '--small-round-kind': lambda value: value in ('edit', 'readback'),
                           '--author-family': family, '--reviewed-family': family},
                    repeated=('--author-family', '--reviewed-family'))
            and (('--small-round' in flags) == ('--small-round-kind' in flags))
            and len(arguments) in (2, 3) and bool(IDENTIFIER.fullmatch(arguments[0]))
            and bool(IDENTIFIER.fullmatch(arguments[1]))
            and (len(arguments) == 2 or bool(arguments[2]) and not arguments[2].startswith('-')))


def allowed(event, scope):
    tool = event.get('tool_name')
    data = event.get('tool_input', {})
    root = Path(scope['root'])
    if tool == 'TaskOutput':
        return data.get('block') is False
    if tool == 'Bash':
        return Path(event.get('cwd', '')).resolve() == root and shell_operation(data, scope, event['session_id'])
    if tool in ('Edit', 'Write', 'Read'):
        name = data.get('file_path')
        if not isinstance(name, str) or not Path(name).is_absolute():
            return False
        path = resolved(name, root)
        if tool == 'Read':
            limit = data.get('limit')
            if skill_reference(name) or control_report(name, scope) or brief(path, scope):
                return True
            return report(path, scope) and type(limit) is int and 1 <= limit <= 6
        return brief(path, scope)
    return True


def deny(event, detail=''):
    tool = event.get('tool_name', 'unknown tool')
    operation = event.get('tool_input', {}).get('command', event.get('tool_input', {}).get('file_path', tool))
    print(json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse',
        'permissionDecision': 'deny', 'permissionDecisionReason':
        f'Orchestrator blocked {tool}: {str(operation)[:160]}. '
        'For listed orchestration controls, use the exact command and path grammar in local.md. '
        'Otherwise, dispatch a worker for this edit, render, read, or live check. '
        'Use background execution for dispatches and waits. Keep the session marker active. ' + detail}}))


def check():
    event = json.load(sys.stdin)
    path = marker(event.get('session_id'))
    if not path.exists() or event.get('agent_id'):
        return
    try:
        scope = json.loads(path.read_text())
        if scope['session_id'] != event['session_id'] or not allowed(event, scope):
            deny(event)
    except (OSError, ValueError, KeyError, TypeError):
        deny(event, 'Ask a worker to check the session scope and input.')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    mark = commands.add_parser('mark')
    for name in ('session', 'root', 'brief-dir', 'run-dir'):
        mark.add_argument('--' + name, required=True)
    commands.add_parser('check')
    args = parser.parse_args()
    try:
        register(args) if args.command == 'mark' else check()
        return 0
    except (ValueError, OSError, TypeError) as error:
        print(error, file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
