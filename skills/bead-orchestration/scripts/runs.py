"""Dispatch model work or bounded checks and collect reports.

dispatch NAME checks /absolute/brief.txt reads {"command": ["df", "-h"]}.
Use the registered brief directory and run dispatch.sh in the background.
ORCH_WORKTREE selects the check's cwd; ORCH_RUN_DIR receives NAME.json,
NAME.summary, NAME.exit, and its log. Repeated names get -r2, -r3, etc.
This route uses fleet-check on PATH, without fleet-pick, fleet-run, or bd.
It returns the runner's exit code; unsupported argv produces a rejection report.
Other dispatch lanes retain their model worker behavior.
The pre-launch bd show read has a 60-second budget, including lock retries
and command runtime, with 1, 2, 4, then at most 8 seconds between attempts.
"""

import argparse
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import time


DEFAULT_MAX_LIVE = 5
CAP_REACHED = 6
SMALL_ROUND_SECONDS = 600
DISPATCH_BD_WAIT_SECONDS = 60
DISPATCH_BD_BACKOFF_SECONDS = (1, 2, 4, 8)


def records(directory, bead):
    pattern = re.compile(re.escape(bead) + r'(?:-r([0-9]+))?\.log')
    return sorted((path for path in directory.glob(bead + '*.log') if pattern.fullmatch(path.name)),
                  key=lambda path: int(pattern.fullmatch(path.name).group(1) or 1))


def saved_report(prefix):
    path = Path(prefix + '.supervisor.json')
    return json.loads(path.read_text()) if path.exists() else None


def supervisor_summary(prefix, report):
    stop = 'stop not requested'
    if report['supervisor_status'] in (124, 125):
        stop = 'stop confirmed' if report['stop_confirmed'] else 'stop unconfirmed; held'
    completion = 'completed result present (worker summary)' if report['completed_result'] else 'no completed result'
    remaining = ' '.join(report['remaining_work'].splitlines())
    replacement = report.get('replacement') or 'none'
    if report.get('replacement_account'):
        replacement += '; account: ' + report['replacement_account']
    return (
        f"Run: {Path(prefix).name}; account: {report['account']}; supervisor: {report['supervisor_status']}; "
        f"child: {report['child_status']}\n"
        f"Deadline: {report['deadline_seconds']} seconds; {stop}; {completion}\n"
        f'Remaining work: {remaining}\n'
        'Inspect completed results and partial effects before replacement; dispatcher owns the decision.\n'
        f'Replacement: {replacement}\n'
    )


def publish_report(prefix, report):
    Path(prefix + '.supervisor.json').write_text(json.dumps(report) + '\n')
    Path(prefix + '.supervisor.summary').write_text(supervisor_summary(prefix, report))


def record_lost_supervisor(prefix):
    summary = Path(prefix + '.summary')
    report = dict(json.loads(Path(prefix + '.job.json').read_text()),
                  supervisor_status=125, child_status=None, stop_confirmed=False,
                  completed_result=summary.exists() and bool(summary.read_text().strip()),
                  replacement=None)
    publish_report(prefix, report)
    Path(prefix + '.exit').write_text('125\n')
    return report


def effects_snapshot(worktree, directory, prefix):
    job = json.loads(Path(prefix + '.job.json').read_text())
    diff = subprocess.check_output(['git', 'diff', '--binary', job['starting_commit']], cwd=worktree)
    status = subprocess.check_output(['git', 'status', '--short'], cwd=worktree, text=True)
    untracked = subprocess.check_output(['git', 'ls-files', '--others', '--exclude-standard', '-z'], cwd=worktree)
    digest = hashlib.sha256(diff)
    digest.update(subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=worktree))
    for name in untracked.split(b'\0'):
        if not name:
            continue
        path = worktree / os.fsdecode(name)
        if path.is_relative_to(directory):
            continue
        digest.update(name)
        digest.update(os.fsencode(os.readlink(path)) if path.is_symlink() else path.read_bytes())
    evidence = {'status': status, 'diff': diff.decode(errors='replace')}
    for suffix in ('summary', 'log'):
        path = Path(prefix + '.' + suffix)
        content = path.read_bytes() if path.exists() else b''
        digest.update(content)
        evidence[suffix] = content.decode(errors='replace')
    evidence['digest'] = digest.hexdigest()
    return evidence


def inspect_run(run, effects, remaining):
    worktree, directory = run_dir()
    prefix = str(directory / run)
    report = saved_report(prefix)
    if not report and Path(prefix + '.job.json').exists() and not Path(prefix + '.exit').exists():
        try:
            os.kill(int(Path(prefix + '.pid').read_text()), 0)
        except ProcessLookupError:
            report = record_lost_supervisor(prefix)
    if not report or report['supervisor_status'] not in (124, 125):
        raise ValueError('inspection requires a timed-out or interrupted small round; other runs stay held')
    if not report['stop_confirmed']:
        group = Path(prefix + '.pgid')
        if not group.exists() or not group_stopped(int(group.read_text())):
            raise ValueError('inspection requires a confirmed stop; unknown termination stays held')
        report['stop_confirmed'] = True
        publish_report(prefix, report)
    evidence = effects_snapshot(worktree, directory, prefix)
    path = Path(prefix + '.inspection.json')
    if effects is not None or remaining is not None:
        if not effects or not effects.strip() or not remaining or not remaining.strip():
            raise ValueError('record both partial-effect assessment and remaining work')
        if not path.exists() or json.loads(path.read_text())['digest'] != evidence['digest']:
            raise ValueError('run inspect without arguments first; effects changed or were not inspected')
        evidence.update(effects=effects, remaining_work=remaining)
        Path(prefix + '.recovery.json').write_text(json.dumps(evidence) + '\n')
        print(f'{run}: dispatcher inspection recorded; replacement remains manual')
    else:
        path.write_text(json.dumps(evidence) + '\n')
        print(supervisor_summary(prefix, report), end='')
        print('Working tree:\n' + evidence['status'] + evidence['diff'])
        print('Worker result:\n' + evidence['summary'])
        print('Worker log:\n' + evidence['log'])
    return 0


def reserve_run(directory, name):
    directory.mkdir(parents=True, exist_ok=True)
    attempt = 1
    while True:
        stem = directory / (name if attempt == 1 else f'{name}-r{attempt}')
        try:
            return str(stem), stem.with_suffix(stem.suffix + '.log').open('x')
        except FileExistsError:
            attempt += 1


def dispatch_check(name, brief):
    worktree, directory = run_dir()
    path = Path(brief)
    if not path.is_absolute() or path.suffix not in ('.txt', '.md'):
        raise ValueError('checks needs an absolute JSON brief path ending in .txt or .md')
    data = json.loads(path.read_text())
    if (not isinstance(data, dict) or set(data) != {'command'} or not isinstance(data['command'], list)
            or not data['command'] or not all(isinstance(word, str) for word in data['command'])):
        raise ValueError('check brief must contain only a command array of argv strings')
    prefix, log = reserve_run(directory, name)
    Path(prefix + '.pid').write_text(str(os.getpid()) + '\n')
    report = Path(prefix + '.json')
    command = ['fleet-check', '--report', str(report), '--', *data['command']]
    try:
        Path(prefix + '.command.json').write_text(json.dumps(command) + '\n')
        with log:
            code = subprocess.run(command, cwd=worktree, stdin=subprocess.DEVNULL,
                                  stdout=log, stderr=log).returncode
        code = code if code >= 0 else 128 - code
        outcome = json.loads(report.read_text())['outcome'] if report.exists() else 'report_missing'
    except OSError as error:
        log.close()
        code, outcome = 2, 'dispatch_error'
        Path(prefix + '.log').write_text(str(error) + '\n')
    Path(prefix + '.summary').write_text(f'Check {name}: {outcome}; exit {code}\nReport: {report}\n')
    Path(prefix + '.exit').write_text(str(code) + '\n')
    print(f'{name}: {outcome}; run {prefix}')
    return code


def run_dir():
    worktree = Path(os.environ['ORCH_WORKTREE']).resolve()
    return worktree, Path(os.environ.get('ORCH_RUN_DIR', worktree / 'docs/superpowers/bead-runs')).resolve()


def checkout_holding(directory):
    while not directory.is_dir():
        directory = directory.parent
    top = subprocess.run(['git', 'rev-parse', '--show-toplevel'], cwd=directory,
                         capture_output=True, text=True)
    return None if top.returncode else Path(top.stdout.strip())


def identifier(value):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', value):
        raise argparse.ArgumentTypeError('expected a bead id')
    return value


def store_environment(directory):
    env = os.environ.copy()
    override = env.get('BEADS_DIR')
    message = 'Cannot resolve an existing goal store; set BEADS_DIR to its directory.'
    if override is not None:
        store = Path(override).resolve()
        if not override or not store.is_dir():
            raise ValueError(message)
        env['BEADS_DIR'] = str(store)
        discovery = store
    else:
        discovery = directory
        while not discovery.is_dir():
            discovery = discovery.parent
        checkout = subprocess.run(['git', 'rev-parse', '--show-toplevel'], cwd=discovery,
                                  capture_output=True, text=True)
        if checkout.returncode:
            raise ValueError(message)
    located = subprocess.run(['bd', 'where', '--json'], cwd=discovery, env=env,
                             capture_output=True, text=True)
    if located.returncode:
        raise ValueError(message)
    location = json.loads(located.stdout)
    resolved = Path(location['path']).resolve()
    database = location.get('database_path')
    # bd can report a configuration-only directory alongside an ancestor's database.
    if (not resolved.is_dir() or not database or not Path(database).exists() or
            not Path(database).resolve().is_relative_to(resolved) or
            (override is not None and
             Path(location.get('redirected_from', location['path'])).resolve() != store)):
        raise ValueError(message)
    env['BEADS_DIR'] = str(resolved)
    return env


def read_dispatch_child(bead, worktree, env):
    command = ['bd', 'show', bead, '--json']
    started = time.monotonic()
    end = started + DISPATCH_BD_WAIT_SECONDS
    attempt = 0
    failure = None
    while (remaining := end - time.monotonic()) > 0:
        try:
            result = subprocess.run(command, cwd=worktree, env=env, capture_output=True,
                                    text=True, timeout=remaining)
        except subprocess.TimeoutExpired:
            break
        if not result.returncode:
            return json.loads(result.stdout)[0]
        failure = (result.stderr or result.stdout).strip() or f'bd exited {result.returncode}'
        if not any(message in failure.lower() for message in (
                'database is locked', 'context canceled', 'lock already held',
                'lock busy:', 'waiting for bootstrap lock')):
            raise ValueError(f'{shlex.join(command)}: {failure}')
        remaining = end - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(DISPATCH_BD_BACKOFF_SECONDS[min(attempt, len(DISPATCH_BD_BACKOFF_SECONDS) - 1)],
                       remaining))
        attempt += 1
    elapsed = time.monotonic() - started
    detail = f'; store stayed locked or command canceled; last error: {failure}' if failure else ''
    raise ValueError(f'{shlex.join(command)}: read timed out after {elapsed:.1f} seconds{detail}')


def start_worker(prefix, worktree, env, log):
    # The dispatcher holds its lock until fleet-run has started or the claim can be restored.
    read_fd, write_fd = os.pipe()
    with os.fdopen(read_fd) as startup:
        try:
            process = subprocess.Popen(
                [sys.executable, '-B', str(Path(__file__).resolve()), '_run', prefix, str(write_fd)],
                cwd=worktree, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                start_new_session=True, pass_fds=(write_fd,))
        finally:
            os.close(write_fd)
        outcome = startup.read().strip()
    if outcome != 'started':
        process.wait()
        raise OSError(outcome or 'worker supervisor exited before starting fleet-run')
    return process.pid


def dispatch(bead, lane, extra, yolo, author_families, reviewed_families, review,
             small_round=False, small_round_kind=None, read_only=False, force=None):
    if lane == 'checks':
        return dispatch_check(bead, extra)
    worktree, directory = run_dir()
    if small_round != (small_round_kind is not None):
        raise ValueError('--small-round requires --small-round-kind edit or readback, and vice versa')
    env = store_environment(directory)
    recovery, previous_prefix = None, None
    previous = [log for log in records(directory, bead) if log.with_suffix('.pid').exists()]
    if previous:
        previous_prefix = str(previous[-1])[:-4]
        report = saved_report(previous_prefix)
        if Path(previous_prefix + '.job.json').exists() and not Path(previous_prefix + '.exit').exists():
            raise ValueError('replacement held: the small round is running or its termination is unknown')
        if report and report['supervisor_status'] in (124, 125):
            recovery_file = Path(previous_prefix + '.recovery.json')
            if not report['stop_confirmed'] or not recovery_file.exists():
                raise ValueError('replacement held: confirm stop and inspect results and partial effects first')
            recovery = json.loads(recovery_file.read_text())
            if recovery['digest'] != effects_snapshot(worktree, directory, previous_prefix)['digest']:
                raise ValueError('replacement held: partial effects changed after inspection')
    child = read_dispatch_child(bead, worktree, env)
    tiers = [label for label in child.get('labels', []) if label.startswith('tier:')]
    if (len(tiers) != 1 or tiers[0] not in ('tier:cheap', 'tier:mid', 'tier:top')
            or not child.get('acceptance_criteria')):
        raise ValueError('work child needs one valid tier label and a done-condition')
    parents = [dep['id'] for dep in child.get('dependencies', []) if dep.get('dependency_type') == 'parent-child']
    if len(parents) != 1:
        raise ValueError('work child needs one goal parent')
    goal = parents[0]
    head = subprocess.run(['git', 'symbolic-ref', '--quiet', '--short', 'HEAD'],
                          cwd=worktree, stdout=subprocess.PIPE, text=True)
    if head.returncode == 1:
        raise ValueError(f'ORCH_WORKTREE {worktree} has a detached HEAD; put it on a branch first: '
                         f'git -C {shlex.quote(str(worktree))} switch -c <branch>')
    head.check_returncode()
    branch = head.stdout.strip()
    start = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=worktree, text=True).strip()
    prefix, log = reserve_run(directory, bead)
    request = ['fleet-pick', '--lane', lane, '--json', '--wave', goal]
    if force is not None:
        request.extend(['--force', force])
    for family in author_families:
        request.extend(['--author-family', family])
    for family in reviewed_families:
        request.extend(['--reviewed-family', family])
    if review:
        request.append('--review')
    try:
        picked = subprocess.run(request, cwd=worktree, capture_output=True, text=True)
    except OSError as error:
        picked = subprocess.CompletedProcess(request, 2, '', f'{error}\n')
    Path(prefix + '.pick.json').write_text(picked.stdout)
    log.write(picked.stderr)
    log.flush()
    if picked.returncode:
        status = f'{bead}: bead status unchanged'
        print(status, file=log)
        log.close()
        Path(prefix + '.exit').write_text(str(picked.returncode) + '\n')
        if picked.stderr:
            print(picked.stderr.rstrip(), file=sys.stderr)
        print(status, file=sys.stderr)
        if 'Review blocked:' in picked.stderr:
            message = f'Review blocked: {bead}; lane: {lane}; ' + picked.stderr.strip()
            subprocess.run(['bd', 'update', bead, '--append-notes', message],
                           cwd=worktree, env=env, stdout=subprocess.DEVNULL)
        return picked.returncode
    claimed = False
    try:
        pick = json.loads(picked.stdout)
        forced_model = (force or '').partition(':')[2]
        if not forced_model and pick['tier'] != tiers[0].removeprefix('tier:'):
            raise ValueError('picked lane tier differs from the child tier')
        main = checkout_holding(directory) or worktree
        copy = f', not the copy in {worktree}' if main != worktree else ''
        commit_instruction = ('Commit nothing; change only the files this bead names and its notes.'
                              if read_only else
                              f'Commit the tracked files you change on {branch}, never files under '
                              'excluded scratch directories; when the bead says no commits, commit nothing.')
        prompt = (
            f'Read child {bead} and goal {goal} with bd show, one issue per bd call. '
            f'Work in {worktree} on branch {branch}.\n'
            f'Starting commit: {start}\n'
            'Write the files this bead names and its notes; change nothing else.\n'
            'Do only this child. Put evidence for every done-condition clause in the named report or summary file.\n'
            f'Write reports and tracker files in the main checkout {main} by absolute path: '
            f'relative docs/superpowers/ paths in the bead or brief mean {main}/docs/superpowers/{copy}, '
            'unless they say the worktree.\n'
            f'Replace its notes through bead-notes {bead} --notes TEXT with one short current state: '
            'Done: ...; in flight: ...; next: ...; evidence: <file>.\n'
            'Start that state with its date from date -u.\n'
            'Carry over the rulings, branch, worktree, starting revision, prerequisite heads, '
            'dependency inputs, and small-call decisions the current notes hold.\n'
            'For trial children within an authorized exploration goal: '
            'Read the trial cost limit, stopping criterion, and separate output from the bead or brief; '
            'if any is missing, record what is pending and stop. '
            'Keep methods with demonstrated useful cases, recording supported examples and failures '
            'even when they cannot finish the whole goal. '
            'In its report, record a dated entry with the question, method, inputs, code version, '
            'result, evidence location, and resulting decision.\n'
            'Use writing-for-humans for prose. '
            f'{commit_instruction} Leave the bead in_progress for review.\n'
            'Leave pushes, PR creation, and deployment to the owning session.\n'
            'You have no later turn: if blocked, record what is pending in its notes and stop.\n'
            'When the bead, goal, code, and repo conventions leave more than one defensible answer '
            'that a bounded trial within the authorized exploration cannot settle, '
            'record the options and end with DECISION: followed by the question. '
            'For choices a bounded trial within the authorized exploration can settle, '
            'record each direction as proposed trial work in its notes and summary, and stop. '
            'Make small calls with a conventional default and note them in the bead.\n'
            'Give every bead you file the label proposed; it waits until the orchestrator or the user approves it.\n'
            'Finish with a summary of at most five lines: outcome, evidence, and pending work.\n'
            f'Summary file: {prefix}.summary\n'
            'Write that summary to the named scratch file as well as the final reply.\n' + extra
        )
        if small_round:
            prompt += (f'\nSmall round: dispatcher declares this a bounded {small_round_kind}.\n'
                       f'Stop-and-report deadline: {SMALL_ROUND_SECONDS} seconds; no automatic replacement.\n')
            Path(prefix + '.job.json').write_text(json.dumps({
                'deadline_seconds': SMALL_ROUND_SECONDS, 'kind': small_round_kind,
                'account': pick['wrapper'], 'starting_commit': start,
                'remaining_work': extra or child['acceptance_criteria']}))
        if recovery:
            prompt += (f'\nPrevious run: {Path(previous_prefix).name}\n'
                       f"Dispatcher partial-effect assessment: {recovery['effects']}\n"
                       f"Remaining work: {recovery['remaining_work']}\n")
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
        subprocess.run(['bd', 'update', bead, '--claim'], cwd=worktree, env=env,
                       stdout=log, stderr=log, check=True)
        claimed = True
        try:
            pid = start_worker(prefix, worktree, dict(env, ORCH_BEAD=bead), log)
        except OSError as error:
            prior_status = child.get('status', 'open')
            status = 'bead status unchanged'
            if prior_status != 'in_progress':
                restored = subprocess.run(['bd', 'update', bead, '--status', prior_status],
                                          cwd=worktree, env=env, stdout=log, stderr=log)
                status = (f'bead status restored to {prior_status}' if restored.returncode == 0
                          else f'could not restore bead status to {prior_status}, see {prefix}.log')
            message = f'{error}; {status}'
            print(message, file=log)
            raise ValueError(message) from error
        Path(prefix + '.pid').write_text(str(pid) + '\n')
        if recovery:
            report['replacement'] = Path(prefix).name
            report['replacement_account'] = pick['wrapper']
            publish_report(previous_prefix, report)
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as error:
        Path(prefix + '.exit').write_text('2\n')
        if not claimed:
            raise ValueError(f'{error}; bead status unchanged') from error
        raise
    finally:
        log.close()
    print(f'{bead}: dispatched; run {prefix}')
    return 0


def group_stopped(group):
    try:
        output = subprocess.run(['ps', '-eo', 'pgid=,stat='], capture_output=True, text=True, timeout=2)
    except (OSError, subprocess.SubprocessError):
        return False
    if output.returncode:
        return False
    return not any(int(fields[0]) == group and not fields[1].startswith('Z')
                   for line in output.stdout.splitlines() if len(fields := line.split()) == 2)


def stop_group(process):
    # The supervisor stays outside the recorded worker group so it can report after SIGKILL.
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(process.pid, sig)
        except ProcessLookupError:
            pass
        except PermissionError:
            return False
        until = time.monotonic() + 2
        while True:
            process.poll()
            if group_stopped(process.pid):
                return True
            if time.monotonic() >= until:
                break
            time.sleep(.02)
    return False


def worker(prefix, launch_fd):
    job_path = Path(prefix + '.job.json')
    job = json.loads(job_path.read_text()) if job_path.exists() else None
    command = json.loads(Path(prefix + '.command.json').read_text())
    with os.fdopen(launch_fd, 'w') as startup:
        try:
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL, start_new_session=job is not None)
        except OSError as error:
            print(error, file=startup)
            if job is not None:
                report = dict(job, supervisor_status=2, child_status=None, stop_confirmed=False,
                              completed_result=False, replacement=None)
                publish_report(prefix, report)
            return 2
        print('started', file=startup)
    if job is not None:
        Path(prefix + '.pgid').write_text(str(process.pid) + '\n')
        timed_out, confirmed = False, False
        deadline = time.monotonic() + job['deadline_seconds']
        try:
            process.wait(timeout=job['deadline_seconds'])
            # A wrapper exit does not establish that its descendants finished.
            while not group_stopped(process.pid):
                if time.monotonic() >= deadline:
                    raise subprocess.TimeoutExpired(command, job['deadline_seconds'])
                time.sleep(.05)
        except subprocess.TimeoutExpired:
            timed_out = True
            confirmed = stop_group(process)
        summary = Path(prefix + '.summary')
        code = (124 if confirmed else 125) if timed_out else (0 if process.returncode == 0 else 1)
        report = dict(job, supervisor_status=code, child_status=process.poll(), stop_confirmed=confirmed,
                      completed_result=summary.exists() and bool(summary.read_text().strip()), replacement=None)
        publish_report(prefix, report)
        print(supervisor_summary(prefix, report), end='', flush=True)
        Path(prefix + '.exit').write_text(str(code) + '\n')
        return code
    code = process.wait()
    code = code if code >= 0 else 128 - code
    Path(prefix + '.exit').write_text(str(code) + '\n')
    return code


def results(beads, exact=False):
    _, directory = run_dir()
    status = 0
    for bead in beads:
        logs = [directory / (bead + '.log')] if exact else records(directory, bead)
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
                    if Path(prefix + '.job.json').exists():
                        record_lost_supervisor(prefix)
                        code = '125'
                    else:
                        code = 'interrupted'
                except PermissionError:
                    pass
            print(f'{log.stem}: exit {code}')
            report = saved_report(prefix)
            if report:
                print(supervisor_summary(prefix, report), end='')
            lines = summary.read_text().splitlines()[:5] if summary.exists() else (
                [] if report else log.read_text().splitlines()[-5:])
            print('\n'.join(lines))
        status = max(status, int(code) if report and code in ('2', '124', '125')
                     else 0 if code == '0' else 2 if code == 'running' else 1)
    return status


def wait_run(run):
    _, directory = run_dir()
    attempts = records(directory, run)
    if not attempts:
        raise ValueError('no recorded run')
    log = attempts[-1]
    prefix = str(log.with_suffix(''))
    while not Path(prefix + '.exit').exists():
        pid_file = Path(prefix + '.pid')
        if pid_file.exists():
            try:
                os.kill(int(pid_file.read_text()), 0)
            except (ProcessLookupError, PermissionError):
                if Path(prefix + '.exit').exists():
                    break
                job = Path(prefix + '.job.json')
                if not job.exists():
                    raise
                record_lost_supervisor(prefix)
        time.sleep(.05)
    return results([log.stem], exact=True)


def running_workers(directory):
    beads = {}

    def record(stem, evidence):
        beads.setdefault(stem, set()).add(evidence)

    processes = subprocess.check_output(['ps', '-axww', '-o', 'pid=,args='], text=True, timeout=2)
    for line in processes.splitlines():
        match = re.search(r'(?:^|[/\s])(?:executable_)?dispatch\.sh\s+([A-Za-z0-9][A-Za-z0-9_.-]*)(?:\s|$)', line)
        if match:
            record(match[1], 'process:' + line.split()[0])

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


def unread_runs(directory, live=None):
    states = {'running': [], 'finished-unread': [], 'stopped': []}
    names = {path.stem for pattern in ('*.log', '*.pid') for path in directory.glob(pattern)}
    if not names:
        return states
    if live is None:
        live = running_workers(directory)
    for name in sorted(names):
        prefix = str(directory / name)
        if name in live and not Path(prefix + '.exit').exists():
            state = 'running'
        elif Path(prefix + '.recorded').exists():
            continue
        elif not Path(prefix + '.exit').exists():
            state = 'stopped'
        else:
            report = saved_report(prefix)
            state = ('stopped' if report and report['supervisor_status'] in (124, 125)
                     else 'finished-unread')
        states[state].append(name)
    return states


def unread_summary(states):
    return '\n'.join(f"{label}: " + (', '.join(states[state]) or 'none') for state, label in (
        ('running', 'Running workers'), ('finished-unread', 'Finished-unread workers'),
        ('stopped', 'Stopped workers')))


def occupied_slots(states):
    return len(states['running']) + len(states['finished-unread'])


def record_run(run):
    directory = Path(os.environ['ORCH_RUN_DIR']).resolve() if 'ORCH_RUN_DIR' in os.environ else run_dir()[1]
    states = unread_runs(directory)
    if run in states['running']:
        raise ValueError('read and record the outcome after the worker stops')
    if not Path(str(directory / run) + '.log').exists():
        raise ValueError('no recorded run')
    Path(str(directory / run) + '.recorded').write_text(str(time.time()) + '\n')
    print(f'{run}: outcome recorded')
    return 0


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
        if (cached['root'] == str(root) and cached['parent'] == parent
                and isinstance(cached['ids'], list)
                and all(isinstance(bead, str) for bead in cached['ids'])
                and math.isfinite(cached['time'])):
            return cached
    except (ValueError, KeyError, TypeError, OSError, OverflowError):
        pass
    return None


def ready_runs(directory, workers):
    files = sorted(path.name for pattern in ('*.log', '*.pid', '*.exit', '*.recorded')
                   for path in directory.glob(pattern))
    return dict(files=files, workers={stem: sorted(evidence) for stem, evidence in workers.items()})


def cache_ready(root, directory, parent, ids, workers, runs):
    temporary = None
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode='w', dir=directory, prefix='.ready-cache-', delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(dict(root=str(root), parent=parent, ids=ids, workers=workers,
                           runs=runs, time=time.time()), stream)
        temporary.replace(ready_cache_path(root, directory, parent))
    except OSError:
        pass
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def store_reader(root, deadline):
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
    # These two commands skip store initialization; refuse an upgrade before a read opens it.
    beads_dir = Path(bd('where')['path'])
    version = bd('version')['version']
    if (beads_dir / '.local_version').read_text().strip() != version:
        raise ValueError('bd version differs from the initialized store; runs.py will not migrate it')
    return bd


def ready_work(root, directory, parent=None, deadline=120, max_live=DEFAULT_MAX_LIVE):
    bd = store_reader(root, deadline)
    workers = running_workers(directory)
    runs = ready_runs(directory, workers)
    states = unread_runs(directory, workers)
    unread = set(states['running'] + states['finished-unread'])
    active = set(workers) | unread
    active |= {re.sub(r'-r[0-9]+$', '', worker) for worker in active}
    ready = bd('ready', '--limit', '0', *(['--parent', parent] if parent else []))
    ids = [bead['id'] for bead in ready
           if bead.get('status') == 'open'
           and bead.get('issue_type') in ('task', 'bug', 'feature', 'chore')
           and not {'owner-action', 'parked', 'orch-state', 'proposed'}.intersection(bead.get('labels') or [])
           and bead['id'] not in active]
    count = occupied_slots(states)
    cache_ready(root, directory, parent, ids, count, runs)
    return ids[:max(0, max_live - count)], count


def marker(session):
    return Path.home() / '.cache/bead-orchestration' / (session + '.json')


COMPACT_SECONDS = 15
GOAL_NOTE_LINES = 15
BD_READ_ERRORS = (ValueError, KeyError, IndexError, OSError, subprocess.SubprocessError)


def compact_hook():
    event = json.load(sys.stdin)
    session = event.get('session_id', '')
    if isinstance(session, str) and re.fullmatch(r'[A-Za-z0-9_-]+', session) and marker(session).exists():
        config = json.loads(marker(session).read_text())
        goal = config['goal']
        try:
            bead = store_reader(Path(config['root']), COMPACT_SECONDS)('show', goal)[0]
        except BD_READ_ERRORS as error:
            print(f'runs: goal {goal} could not be read: ' + ' '.join(str(error).splitlines()))
        else:
            notes = (bead.get('notes') or '').splitlines()
            shown = notes[-GOAL_NOTE_LINES:]
            print(f"Goal {goal}: {bead.get('title', '')}")
            print(f'Goal notes, last {len(shown)} of {len(notes)} lines:' if len(shown) < len(notes)
                  else 'Goal notes:')
            print('\n'.join(shown) or 'none')
        print(unread_summary(unread_runs(Path(config['run_dir']))))
        return 0
    # runs.py dispatch sets ORCH_BEAD for the worker it launches.
    bead_id = os.environ.get('ORCH_BEAD', '')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', bead_id):
        return 0
    try:
        bead = store_reader(Path.cwd(), COMPACT_SECONDS)('show', bead_id)[0]
    except BD_READ_ERRORS as error:
        print(f'runs: your bead {bead_id} could not be read: ' + ' '.join(str(error).splitlines()))
        return 0
    notes = (bead.get('notes') or '').splitlines()
    dated = [n for n, line in enumerate(notes) if re.match(r'\s*[0-9]{4}-[0-9]{2}-[0-9]{2}', line)]
    print(f"Your bead {bead_id}: {bead.get('title', '')}")
    print('Latest dated note:')
    print('\n'.join(notes[dated[-1] if dated else 0:]) or 'none')
    return 0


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
    cached = ready_cache(root, directory, goal)
    stale = ''
    try:
        if mode == 'stop' and held(root, directory, goal):
            return 0
        live = running_workers(directory)
        runs = ready_runs(directory, live)
        # A minute bounds missed external bead edits while avoiding a store read at every turn end.
        if cached and time.time() - cached['time'] < 60 and cached.get('runs') == runs:
            workers = cached['workers']
            ids = cached['ids'][:max(0, DEFAULT_MAX_LIVE - workers)]
            stale = f"; cached ready list, {max(0, int(time.time() - cached['time']))}s old"
        else:
            try:
                ids, workers = ready_work(root, directory, goal, deadline=15)
            except (TimeoutError, subprocess.TimeoutExpired):
                if not cached:
                    raise
                live = running_workers(directory)
                states = unread_runs(directory, live)
                active = set(live) | set(states['running'] + states['finished-unread'])
                active |= {re.sub(r'-r[0-9]+$', '', stem) for stem in active}
                workers = occupied_slots(states)
                ids = [bead for bead in cached['ids'] if bead not in active][:max(0, DEFAULT_MAX_LIVE - workers)]
                age = max(0, int(time.time() - cached['time']))
                stale = f'; cached ready list, {age}s old'
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        detail = ' '.join(str(error).splitlines())
        saved = ''
        if cached:
            age = max(0, int(time.time() - cached['time']))
            saved = f"; last successful ready: {len(cached['ids'])} beads, {age}s old (informational)"
        hook_diagnostic(mode, 'runs: queue could not be read: ' + detail + saved)
        return 0
    states = unread_runs(directory)
    summary = unread_summary(states) if any(states.values()) else ''
    if mode == 'stop' and ids:
        action = 'refresh the queue with runs.py ready, dispatch what it lists' if stale else 'dispatch them'
        print(json.dumps({'decision': 'block', 'reason':
              'Idle ready beads: ' + ', '.join(ids) + stale + f'; {action} in the background, then end the turn.'
              + ('\n' + summary if summary else '')}))
    elif summary:
        hook_diagnostic(mode, summary)
    return 0


def seconds(value):
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError('expected a positive finite number of seconds')
    return number


def positive_integer(value):
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError('expected a positive integer')
    return number


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest='action', required=True)
    start = sub.add_parser('dispatch')
    start.add_argument('--max-live', type=positive_integer, default=DEFAULT_MAX_LIVE,
                       help='cap running plus finished-unread workers (default: 5); exit 6 when full')
    start.add_argument('--yolo', action='store_true',
                       help='inherit a session running without permission prompts')
    start.add_argument('--read-only', action='store_true', help='tell the worker to commit nothing')
    start.add_argument('--force', metavar='SPEC', help='pass the named account or model to fleet-pick')
    start.add_argument('--small-round', action='store_true',
                       help='opt in to a 600-second stop-and-report deadline; replacement stays manual')
    start.add_argument('--small-round-kind', choices=('edit', 'readback'),
                       help='declare a bounded edit or readback in the recorded brief; never research, builds, or waits')
    start.add_argument('--author-family', action='append', default=[],
                       choices=('anthropic', 'openai', 'google'),
                       help="pending writer of the reviewed artifact; see fleet-pick --help")
    start.add_argument('--reviewed-family', action='append', default=[],
                       choices=('anthropic', 'openai', 'google'),
                       help="writer whose contributions completed cross-family review")
    start.add_argument('--review', action='store_true', help='review through an untagged lane, including model.*')
    start.add_argument('bead', type=identifier)
    start.add_argument('effort', help='picker lane, or checks to run fleet-check without a model')
    start.add_argument('extra', nargs='?', default='', help='extra model instructions, or absolute JSON brief for checks')
    sub.add_parser('unread', help='list running, finished-unread, and stopped runs not yet recorded')
    record = sub.add_parser('record', help='record one stopped run outcome after reading result.sh')
    record.add_argument('run', type=identifier)
    result = sub.add_parser('result')
    result.add_argument('beads', nargs='+', type=identifier)
    wait = sub.add_parser('wait', help='wait for the latest attempt of a bead or a named retry')
    wait.add_argument('run', type=identifier)
    inspect = sub.add_parser('inspect', help='inspect stopped results and partial effects before manual replacement')
    inspect.add_argument('run', type=identifier)
    inspect.add_argument('--effects', help='dispatcher assessment, including effects outside git and the run log')
    inspect.add_argument('--remaining-work', help='safe remaining work for a separately authorized replacement')
    ready = sub.add_parser('ready', help='list dispatchable beads in the current bd repo; exits 0 empty, 1 ready, 2 error')
    ready.add_argument('--max-live', type=positive_integer, default=DEFAULT_MAX_LIVE,
                       help='limit output to free slots under this cap (default: 5)')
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
    sub.add_parser('stop', help='Claude Code Stop hook; cache ready for 60s or until runs change; '
                              '15s refresh budget, use cached list on timeout')
    sub.add_parser('compact', help='Claude Code compact hook: a marked session gets its goal notes and '
                                    'unread worker states, a dispatched worker (ORCH_BEAD) its own bead; 15s bd budget')
    internal = sub.add_parser('_run')
    internal.add_argument('prefix')
    internal.add_argument('launch_fd', type=int)
    args = parser.parse_args()
    try:
        if args.action == 'dispatch':
            _, directory = run_dir()
            directory.mkdir(parents=True, exist_ok=True)
            with (directory / '.dispatch.lock').open('a') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                occupied = occupied_slots(unread_runs(directory))
                if occupied >= args.max_live:
                    print(f'runs: worker cap {args.max_live} reached ({occupied} running or finished-unread); '
                          'read and record outcomes or raise with --max-live N after asking the user', file=sys.stderr)
                    return CAP_REACHED
                return dispatch(args.bead, args.effort, args.extra, args.yolo, args.author_family,
                                args.reviewed_family, args.review, args.small_round, args.small_round_kind,
                                args.read_only, args.force)
        if args.action == 'unread':
            print(unread_summary(unread_runs(run_dir()[1])))
            return 0
        if args.action == 'record':
            return record_run(args.run)
        if args.action == 'result':
            return results(args.beads)
        if args.action == 'wait':
            return wait_run(args.run)
        if args.action == 'inspect':
            return inspect_run(args.run, args.effects, args.remaining_work)
        directory = Path(os.environ.get('ORCH_RUN_DIR', Path.cwd() / 'docs/superpowers/bead-runs')).resolve()
        if args.action == 'hold':
            return hold(Path.cwd(), directory, args.goal, args.by)
        if args.action == 'ready':
            ids, _ = ready_work(Path.cwd(), directory, args.parent, args.deadline, args.max_live)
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
        if args.action == 'stop':
            return orchestration_hook('stop')
        if args.action == 'compact':
            return compact_hook()
        return worker(args.prefix, args.launch_fd)
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        detail = ' '.join(str(error).splitlines())
        if args.action == 'stop':
            hook_diagnostic('stop', 'runs: queue could not be read: ' + detail)
            return 0
        if args.action == 'compact':
            print('runs: compaction status could not be read: ' + detail)
            return 0
        print('runs: ' + detail, file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
