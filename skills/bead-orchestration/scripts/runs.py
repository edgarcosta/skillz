import argparse
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys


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
    beads = []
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
        beads.append(path.stem)
    return beads


def ready_work(root, directory, parent=None):
    env = dict(os.environ, BEADS_DOLT_AUTO_START='false')

    def bd(*args):
        result = subprocess.run(['bd', '--readonly', '--sandbox', *args, '--json'],
                                cwd=root, env=env, capture_output=True, text=True, timeout=10)
        if result.returncode:
            raise ValueError((result.stderr or result.stdout).strip() or f'bd exited {result.returncode}')
        return json.loads(result.stdout)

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
    return ids, len(workers)


def marker(session):
    return Path.home() / '.cache/bead-orchestration' / (session + '.json')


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
    ids, workers = ready_work(Path(config['root']), Path(config['run_dir']), config['goal'])
    if mode == 'stop' and ids:
        print(json.dumps({'decision': 'block', 'reason':
              'Idle ready beads: ' + ', '.join(ids) + '; dispatch them in the background, then end the turn.'}))
    elif mode == 'compact':
        print(f'Running workers: {workers}\nDispatchable ready beads: {len(ids)} (first 15)')
        print('\n'.join(ids[:15]))
    return 0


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
    mark = sub.add_parser('mark', help='mark the owning orchestrator session in the current bd repo')
    mark.add_argument('session', type=identifier)
    mark.add_argument('goal', type=identifier)
    sub.add_parser('stop', help='Claude Code Stop hook; read event JSON from stdin')
    sub.add_parser('compact', help='Claude Code compact hook; read event JSON from stdin')
    internal = sub.add_parser('_run')
    internal.add_argument('prefix')
    args = parser.parse_args()
    try:
        if args.action == 'dispatch':
            return dispatch(args.bead, args.effort, args.extra, args.yolo)
        if args.action == 'result':
            return results(args.beads)
        directory = Path(os.environ.get('ORCH_RUN_DIR', Path.cwd() / 'docs/superpowers/bead-runs')).resolve()
        if args.action == 'ready':
            ids, _ = ready_work(Path.cwd(), directory, args.parent)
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
        print('runs: ' + ' '.join(str(error).splitlines()), file=sys.stderr)
        return 0 if args.action in ('stop', 'compact') else 2


if __name__ == '__main__':
    sys.exit(main())
