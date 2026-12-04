import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import time


def run_dir():
    worktree = Path(os.environ['ORCH_WORKTREE']).resolve()
    return worktree, Path(os.environ.get('ORCH_RUN_DIR', worktree / 'docs/superpowers/bead-runs')).resolve()


def identifier(value):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', value):
        raise argparse.ArgumentTypeError('expected a bead id')
    return value


def dispatch(bead, lane, extra, yolo):
    worktree, directory = run_dir()
    child = json.loads(subprocess.check_output(['bd', 'show', bead, '--json'], cwd=worktree))[0]
    tiers = [label for label in child.get('labels', []) if label.startswith('tier:')]
    if (len(tiers) != 1 or tiers[0] not in ('tier:cheap', 'tier:mid', 'tier:top')
            or not child.get('acceptance_criteria')):
        raise ValueError('work child needs one valid tier label and a done-condition')
    parents = [dep['id'] for dep in child.get('dependencies', []) if dep.get('dependency_type') == 'parent-child']
    if len(parents) != 1:
        raise ValueError('work child needs one goal parent')
    goal = parents[0]
    branch = subprocess.check_output(['git', 'symbolic-ref', '--short', 'HEAD'],
                                     cwd=worktree, text=True).strip()
    start = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=worktree, text=True).strip()
    directory.mkdir(parents=True, exist_ok=True)
    attempt = 1
    while True:
        stem = directory / (bead if attempt == 1 else f'{bead}-r{attempt}')
        try:
            log = stem.with_suffix(stem.suffix + '.log').open('x')
            break
        except FileExistsError:
            attempt += 1
    prefix = str(stem)
    picked = subprocess.run(['fleet-pick', '--lane', lane, '--json', '--wave', goal], cwd=worktree,
                            capture_output=True, text=True)
    Path(prefix + '.pick.json').write_text(picked.stdout)
    log.write(picked.stderr)
    log.flush()
    if picked.returncode:
        log.close()
        Path(prefix + '.exit').write_text(str(picked.returncode) + '\n')
        sys.stderr.write(picked.stderr)
        return picked.returncode
    try:
        pick = json.loads(picked.stdout)
        if pick['tier'] != tiers[0].removeprefix('tier:'):
            raise ValueError('picked lane tier differs from the child tier')
        prompt = (
            f'Read child {bead} and goal {goal} with bd show. Work in {worktree} on branch {branch}.\n'
            f'Starting commit: {start}\n'
            'Write the files this bead names and its notes; change nothing else.\n'
            'Do only this child. Append evidence for every done-condition clause to its notes.\n'
            'Use writing-for-humans for prose. '
            f'Commit the named changes on {branch} and leave the bead in_progress for review.\n'
            'Leave pushes, PR creation, and deployment to the owning session.\n'
            'You have no later turn: if blocked, record what is pending in its notes and stop.\n'
            'When the bead, goal, code, and repo conventions leave more than one defensible answer, '
            'record the options and end with DECISION: followed by the question. '
            'Make small calls with a conventional default and note them in the bead.\n'
            'Finish with a summary of at most five lines: outcome, evidence, and pending work.\n'
            f'Summary file: {prefix}.summary\n'
            'Write that summary to the named scratch file as well as the final reply.\n' + extra
        )
        Path(prefix + '.prompt').write_text(prompt)
        args = shlex.split(pick['args'])
        bypass = []
        if yolo:
            bypass = ['--dangerously-bypass-approvals-and-sandbox' if pick['family'] == 'openai'
                      else '--dangerously-skip-permissions']
        if pick['family'] == 'openai':
            command = ['fleet-run', pick['wrapper'], 'exec', *args, *bypass, prompt]
        elif pick['family'] in ('anthropic', 'google'):
            command = ['fleet-run', pick['wrapper'], '-p', prompt, *args, *bypass]
        else:
            raise ValueError('unsupported picked CLI family')
        Path(prefix + '.command.json').write_text(json.dumps(command))
        subprocess.run(['bd', 'update', bead, '--claim'], cwd=worktree,
                       stdout=log, stderr=log, check=True)
        process = subprocess.Popen([sys.executable, '-B', str(Path(__file__).resolve()), '_run', prefix],
                         cwd=worktree, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                         start_new_session=True)
        Path(prefix + '.pid').write_text(str(process.pid) + '\n')
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError):
        Path(prefix + '.exit').write_text('2\n')
        raise
    finally:
        log.close()
    print(f'{bead}: dispatched; run {prefix}')
    return 0


def worker(prefix):
    try:
        command = json.loads(Path(prefix + '.command.json').read_text())
        code = subprocess.run(command, stdin=subprocess.DEVNULL).returncode
        code = code if code >= 0 else 128 - code
    except OSError as error:
        print(error, file=sys.stderr)
        code = 2
    Path(prefix + '.exit').write_text(str(code) + '\n')
    return code


def results(beads):
    _, directory = run_dir()
    status = 0
    for bead in beads:
        pattern = re.compile(re.escape(bead) + r'(?:-r([0-9]+))?\.log')
        logs = [path for path in directory.glob(bead + '*.log') if pattern.fullmatch(path.name)]
        logs.sort(key=lambda path: int(pattern.fullmatch(path.name).group(1) or 1))
        if not logs:
            print(f'{bead}: no runs')
            status = 2
            continue
        for log in logs:
            prefix = str(log)[:-4]
            exit_file, summary = Path(prefix + '.exit'), Path(prefix + '.summary')
            code = exit_file.read_text().strip() if exit_file.exists() else 'running'
            pid_file = Path(prefix + '.pid')
            if code == 'running' and pid_file.exists():
                try:
                    os.kill(int(pid_file.read_text().strip()), 0)
                except ProcessLookupError:
                    code = 'interrupted'
                except PermissionError:
                    pass
            print(f'{log.stem}: exit {code}')
            lines = summary.read_text().splitlines()[:5] if summary.exists() else log.read_text().splitlines()[-5:]
            print('\n'.join(lines))
        status = max(status, 0 if code == '0' else 2 if code == 'running' else 1)
    return status


def running_workers(directory):
    beads = {}

    def record(stem, evidence):
        beads.setdefault(stem, set()).add(evidence)

    processes = subprocess.check_output(['ps', '-axww', '-o', 'pid=,args='], text=True, timeout=2)
    for line in processes.splitlines():
        match = re.search(r'(?:^|[/\s])dispatch\.sh\s+([A-Za-z0-9][A-Za-z0-9_.-]*)(?:\s|$)', line)
        if match:
            record(match[1], 'process:' + line.split()[0])

    latest = {}
    for path in directory.glob('*.log'):
        bead = re.sub(r'-r[0-9]+$', '', path.stem)
        if bead not in latest or path.stat().st_mtime_ns > latest[bead].stat().st_mtime_ns:
            latest[bead] = path
    for path in latest.values():
        if not path.with_suffix('.pid').exists() and not path.with_suffix('.exit').exists():
            record(path.stem, 'log:' + path.name)

    for path in directory.glob('*.pid'):
        if path.with_suffix('.exit').exists():
            continue
        try:
            pid = int(path.read_text().strip())
            if pid <= 0:
                continue
            os.kill(pid, 0)
        except (ValueError, FileNotFoundError, ProcessLookupError):
            continue
        except PermissionError:
            pass
        record(path.stem, 'pid:' + str(pid))
    return beads


def worker_evidence(workers, bead):
    return {item for stem, evidence in workers.items()
            if stem == bead or re.sub(r'-r[0-9]+$', '', stem) == bead for item in evidence}


def hold_path(root, directory, goal):
    key = hashlib.sha256(json.dumps([str(root), goal]).encode()).hexdigest()
    return directory / f'triage-hold-{key}.json'


def hold(root, directory, goal, bead):
    evidence = worker_evidence(running_workers(directory), bead)
    if not evidence:
        raise ValueError('triage hold needs a running worker')
    directory.mkdir(parents=True, exist_ok=True)
    hold_path(root, directory, goal).write_text(json.dumps({'by': bead, 'evidence': sorted(evidence)}) + '\n')
    return 0


def held(root, directory, goal):
    path = hold_path(root, directory, goal)
    if not path.exists():
        return False
    config = json.loads(path.read_text())
    if set(config['evidence']) & worker_evidence(running_workers(directory), config['by']):
        return True
    path.unlink(missing_ok=True)
    return False


def ready_cache_path(root, directory, parent):
    key = hashlib.sha256(json.dumps([str(root), parent]).encode()).hexdigest()
    return directory / f'ready-cache-{key}.json'


def ready_cache(root, directory, parent):
    path = ready_cache_path(root, directory, parent)
    try:
        cached = json.loads(path.read_text())
        if cached['root'] == str(root) and cached['parent'] == parent:
            age = max(0, int(time.time() - cached['time']))
            return f"; last successful ready: {len(cached['ids'])} beads, {age}s old (informational)"
    except (ValueError, KeyError, TypeError, OSError, OverflowError):
        pass
    return ''


def cache_ready(root, directory, parent, ids):
    temporary = None
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode='w', dir=directory, prefix='.ready-cache-', delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(dict(root=str(root), parent=parent, ids=ids, time=time.time()), stream)
        temporary.replace(ready_cache_path(root, directory, parent))
    except OSError:
        pass
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def ready_work(root, directory, parent=None, deadline=120):
    end = time.monotonic() + deadline
    env = dict(os.environ, BEADS_DOLT_AUTO_START='false')

    def bd(*args):
        failure = 'no attempt completed'
        for attempt in range(3):
            remaining = end - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f'bd {args[0]}: deadline exceeded; last error: {failure}')
            try:
                result = subprocess.run(['bd', '--readonly', '--sandbox', *args, '--json'],
                                        cwd=root, env=env, capture_output=True, text=True, timeout=remaining)
            except subprocess.TimeoutExpired as error:
                if attempt == 0:
                    failure = error
            else:
                if not result.returncode:
                    return json.loads(result.stdout)
                failure = ValueError((result.stderr or result.stdout).strip() or f'bd exited {result.returncode}')
            remaining = end - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f'bd {args[0]}: deadline exceeded; last error: {failure}')
            if attempt == 2:
                raise failure
            delay = min(attempt + 1, remaining)
            time.sleep(delay)

    # bd's read-only flag does not suppress its version-bump migration.
    # These two commands skip store initialization; refuse an upgrade before ready opens it.
    beads_dir = Path(bd('where')['path'])
    version = bd('version')['version']
    if (beads_dir / '.local_version').read_text().strip() != version:
        raise ValueError('bd version differs from the initialized store; ready will not migrate it')
    workers = running_workers(directory)
    active = set(workers) | {re.sub(r'-r[0-9]+$', '', worker) for worker in workers}
    ready = bd('ready', '--limit', '0', *(['--parent', parent] if parent else []))
    ids = [bead['id'] for bead in ready
           if bead.get('status') == 'open'
           and bead.get('issue_type') in ('task', 'bug', 'feature', 'chore')
           and not {'owner-action', 'parked', 'orch-state'}.intersection(bead.get('labels') or [])
           and bead['id'] not in active]
    cache_ready(root, directory, parent, ids)
    queue = {bead['id'] for bead in ready}
    counted = {re.sub(r'-r[0-9]+$', '', stem) for stem, evidence in workers.items()
               if stem in queue or re.sub(r'-r[0-9]+$', '', stem) in queue
               or any(not item.startswith('process:') for item in evidence)}
    return ids, len(counted)


def marker(session):
    return Path.home() / '.cache/bead-orchestration' / (session + '.json')


def hook_diagnostic(mode, line):
    print(json.dumps({'systemMessage': line}) if mode == 'stop' else line)


def orchestration_hook(mode):
    event = json.load(sys.stdin)
    if mode == 'stop' and event.get('stop_hook_active') is True:
        return 0
    session = event.get('session_id', '')
    if not isinstance(session, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', session):
        return 0
    path = marker(session)
    if not path.exists():
        return 0
    config = json.loads(path.read_text())
    root, directory, goal = Path(config['root']), Path(config['run_dir']), config['goal']
    try:
        if mode == 'stop' and held(root, directory, goal):
            return 0
        ids, workers = ready_work(root, directory, goal, deadline=15)
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        detail = ' '.join(str(error).splitlines())
        hook_diagnostic(mode, 'runs: queue could not be read: ' + detail + ready_cache(root, directory, goal))
        return 0
    if mode == 'stop' and ids:
        print(json.dumps({'decision': 'block', 'reason':
              'Idle ready beads: ' + ', '.join(ids) + '; dispatch them in the background, then end the turn.'}))
    elif mode == 'compact':
        print(f'Running workers: {workers}\nDispatchable ready beads: {len(ids)} (first 15)')
        print('\n'.join(ids[:15]))
    return 0


def seconds(value):
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError('expected a positive finite number of seconds')
    return number


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest='action', required=True)
    start = sub.add_parser('dispatch')
    start.add_argument('--yolo', action='store_true',
                       help='inherit a session running without permission prompts')
    start.add_argument('bead', type=identifier)
    start.add_argument('effort', help='named picker lane; the pick supplies model effort and arguments')
    start.add_argument('extra', nargs='?', default='')
    result = sub.add_parser('result')
    result.add_argument('beads', nargs='+', type=identifier)
    ready = sub.add_parser('ready', help='list dispatchable beads in the current bd repo; exits 0 empty, 1 ready, 2 error')
    ready.add_argument('--parent', type=identifier, help='limit work to this goal')
    ready.add_argument('--deadline', type=seconds, default=os.environ.get('ORCH_READY_DEADLINE', '120'),
                       help='total bd read budget in seconds (ORCH_READY_DEADLINE; default: 120); '
                            'up to 3 attempts per call with 1s then 2s backoff')
    mark = sub.add_parser('mark', help='mark the owning orchestrator session in the current bd repo')
    mark.add_argument('session', type=identifier)
    mark.add_argument('goal', type=identifier)
    triage = sub.add_parser('hold', help='allow Stop during goal triage until the current worker run ends')
    triage.add_argument('goal', type=identifier)
    triage.add_argument('--by', required=True, type=identifier, help='running bead doing the triage')
    sub.add_parser('stop', help='Claude Code Stop hook; 15s read budget, allow stop on errors with a system message and cached count and age')
    sub.add_parser('compact', help='Claude Code compact hook; 15s read budget, report errors with cached count and age on stdout')
    internal = sub.add_parser('_run')
    internal.add_argument('prefix')
    args = parser.parse_args()
    try:
        if args.action == 'dispatch':
            return dispatch(args.bead, args.effort, args.extra, args.yolo)
        if args.action == 'result':
            return results(args.beads)
        directory = Path(os.environ.get('ORCH_RUN_DIR', Path.cwd() / 'docs/superpowers/bead-runs')).resolve()
        if args.action == 'hold':
            return hold(Path.cwd(), directory, args.goal, args.by)
        if args.action == 'ready':
            ids, _ = ready_work(Path.cwd(), directory, args.parent, args.deadline)
            if ids:
                print('\n'.join(ids))
            return int(bool(ids))
        if args.action == 'mark':
            if not re.fullmatch(r'[A-Za-z0-9_-]+', args.session):
                raise ValueError('expected a harness session id using letters, digits, hyphens, or underscores')
            path = marker(args.session)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({'root': str(Path.cwd()), 'run_dir': str(directory),
                                        'goal': args.goal}) + '\n')
            return 0
        if args.action in ('stop', 'compact'):
            return orchestration_hook(args.action)
        return worker(args.prefix)
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        detail = ' '.join(str(error).splitlines())
        if args.action in ('stop', 'compact'):
            hook_diagnostic(args.action, 'runs: queue could not be read: ' + detail)
            return 0
        print('runs: ' + detail, file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
