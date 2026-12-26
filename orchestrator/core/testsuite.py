"""Named validation tests: isolated work copies, bounded parallelism and replay.

This is directory isolation for trusted configured commands, NOT an OS sandbox.
A parallel-safe test must not share databases, ports or other external state.
"""
import concurrent.futures
import os
import shutil
import stat
import sys
from contextvars import copy_context
from pathlib import Path

from .procs import LOG_LABEL, CommandNotFound, run_process, unique_dir
from .util import safe_name, stamp
from .validation_progress import digest


def _below(path, root):
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _lexically_inside(parent, target):
    # A relative link must never step out of a relocated root, even if it
    # re-enters the original root by name (../original_repo/file).
    depth = len(parent.parts)
    for part in target.parts:
        if part == '..':
            if depth == 0:
                return False
            depth -= 1
        elif part != '.':
            depth += 1
    return True


def _copy(source, dest, cancel, **kw):
    def copy_file(src, dst):
        if _cancelled(cancel):
            raise InterruptedError('copy cancelled')
        return shutil.copy2(src, dst)
    if _cancelled(cancel):
        raise InterruptedError('copy cancelled')
    return shutil.copytree(source, dest, copy_function=copy_file, **kw)


def _snapshot(source, dest, cancel=None):
    """Copy current files (including uncommitted/ignored inputs), not Git metadata.

    Relative internal links can be reproduced without sharing writable files.
    Reject absolute, dangling, external or ambiguous Windows reparse links.
    Never use hard links to the candidate or between test copies.
    """
    root = Path(source).resolve()
    for directory, dirs, files in os.walk(root, followlinks=False):
        if _cancelled(cancel):
            raise InterruptedError('isolated copy cancelled')
        dirs[:] = [n for n in dirs if n.casefold() != '.git']
        for name in dirs + [n for n in files if n.casefold() != '.git']:
            p = Path(directory) / name
            info = p.lstat()
            if p.is_symlink():
                target = Path(os.readlink(p))
                if (target.is_absolute() or target.drive or not _lexically_inside(p.parent.relative_to(root), target)
                        or not _below(p.resolve(strict=True), root)):
                    raise ValueError(f'Link that cannot be isolated: {p.relative_to(root)}')
                # Git metadata is excluded from copies, even if linked locally.
                if any(part.casefold() == '.git' for part in p.resolve(strict=True).relative_to(root).parts):
                    raise ValueError(f'Link to Git metadata: {p.relative_to(root)}')
            elif getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0):
                raise ValueError(f'Reparse point that cannot be isolated: {p.relative_to(root)}')
            elif not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
                raise ValueError(f'Special file that cannot be isolated: {p.relative_to(root)}')
    _copy(root, dest, cancel, symlinks=True, ignore=lambda _d, names: [n for n in names if n.casefold() == '.git'])



def _retry_readonly_delete(root, fn, path, error):
    """Retry only deletion of a verified, local Windows read-only entry.

    Do not chmod a symlink/junction, traverse a reparse parent, or relax ACLs.
    Any second error propagates, so cleanup cannot become a false green gate.
    """
    if (not isinstance(error, PermissionError) or getattr(error, 'winerror', None) != 5
            or fn not in (os.unlink, os.remove, os.rmdir)):
        raise error
    p = Path(os.path.abspath(path))
    try:
        relative = p.relative_to(root)
    except ValueError:
        raise error
    # lstat every component without following links. The caller has already
    # drained the contained process group, and owns this private directory.
    current = root
    for part in ('', *relative.parts):
        current = current / part
        info = current.lstat()
        if (stat.S_ISLNK(info.st_mode)
                or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise error
    if not getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_READONLY:
        raise error
    # Hard links made by a test might refer to files outside the private tree.
    if stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
        raise error
    if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
        raise error
    os.chmod(p, stat.S_IWRITE)
    fn(p)


def _remove_tree(path):
    if os.name != 'nt':
        shutil.rmtree(path)
        return
    root = Path(os.path.abspath(path))
    # Do not resolve the root: a test might have replaced it with a junction.
    info = root.lstat()
    if (not stat.S_ISDIR(info.st_mode) or getattr(info, 'st_file_attributes', 0)
            & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise OSError(f'Unsafe folder for the cleanup: {root}')

    def onexc(fn, name, error):
        _retry_readonly_delete(root, fn, name, error)

    if sys.version_info >= (3, 12):
        shutil.rmtree(root, onexc=onexc)
    else:
        shutil.rmtree(root, onerror=lambda fn, name, exc: onexc(fn, name, exc[1]))

def suite_command(step):
    return 'test_suite:' + step['name']


def _cancelled(cancel):
    return cancel is not None and cancel.is_set()


def _case(case, index, snapshot, directory, env, timeout, cancel):
    name = case['name']
    root = directory / f'case-{index:04d}-{safe_name(name)}'
    root.mkdir()
    work, tmp = root / 'work', root / 'tmp'
    result = {'name': name, 'command': ' '.join(case['command']), 'exit': -1,
              'log': '', 'stderr_log': '', 'tail': '', 'complete': False, 'directory': str(root)}
    if _cancelled(cancel):
        result['tail'] = 'cancelled'
        return result
    # Each child gets its own copy and temporary location. A failure during
    # preparation must not be interpreted as a complete test result.
    try:
        _copy(snapshot, work, cancel, symlinks=True)
        tmp.mkdir()
    except (OSError, ValueError) as ex:
        result['tail'] = f'The isolated folder could not be prepared: {ex}'
        return result
    run_env = {**env, 'TMPDIR': str(tmp), 'TMP': str(tmp), 'TEMP': str(tmp),
               'PWD': str(work), 'XDG_CACHE_HOME': str(tmp / 'cache')}
    command = list(case['command'])
    executable = Path(command[0])
    if not executable.is_absolute() and ('/' in command[0] or '\\' in command[0]):
        path = (work / executable).resolve()
        if not _below(path, work):
            result['tail'] = 'The relative program is outside the isolated folder'
            return result
        command[0] = str(path)
    # The caller copies the process registry ContextVar into EACH worker.
    # If process containment raises, let it propagate and retain the work
    # directory for recovery instead of deleting a possibly live cwd.
    try:
        r = run_process(command, work, root, 'test', timeout=case.get('timeout_seconds', timeout),
                        env=run_env, cancel=cancel)
    except CommandNotFound as ex:
        result['tail'] = str(ex)
    else:
        result.update(exit=-1 if r.timed_out or r.cancelled else r.returncode,
                      log=str(r.stdout_path), stderr_log=str(r.stderr_path), duration_seconds=r.duration,
                      tail=(r.stdout + ('\n[stderr]\n' + r.stderr if r.stderr else ''))[-1800:] +
                      ('\n[timeout]' if r.timed_out else ''), complete=r.returncode >= 0 and not (r.timed_out or r.cancelled))
    try:
        _remove_tree(work)
        _remove_tree(tmp)
    except OSError as ex:
        # No successful gate if isolated workspace cleanup is uncertain.
        result.update(exit=-1, complete=False, tail=result['tail'] + f'\nThe folder could not be removed: {ex}')
    return result


def _execute(cases, snapshot, directory, env, timeout, workers, cancel):
    """Run contiguous parallel-safe cases in bounded batches; exclusive cases
    are barriers. Results remain in original configured order, not finish order.
    """
    results = []
    batch = []

    def flush():
        if not batch:
            return
        if workers == 1:
            for i, case in batch:
                results.append(_case(case, i, snapshot, directory, env, timeout, cancel))
        else:
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
                # Keep at most `workers` cases submitted, even for large suites.
                # Containment exceptions propagate BEFORE launching replacements.
                pending, completed = {}, {}
                remaining = iter(batch)

                def submit_next():
                    item = next(remaining, None)
                    if item is not None:
                        i, case = item
                        future = pool.submit(copy_context().run, _case, case, i, snapshot,
                                             directory, env, timeout, cancel)
                        pending[future] = i

                for _ in range(min(workers, len(batch))):
                    submit_next()
                while pending:
                    done, _ = concurrent.futures.wait(pending, return_when=concurrent.futures.FIRST_COMPLETED)
                    for future in done:
                        completed[pending.pop(future)] = future.result()
                    for _ in done:
                        submit_next()
                results.extend(completed[i] for i, _ in batch)
        batch.clear()

    for i, case in cases:
        if case.get('parallel_safe', False):
            batch.append((i, case))
        else:
            flush()
            results.append(_case(case, i, snapshot, directory, env, timeout, cancel))
    flush()
    return results


def run_suite(step, cwd, log_dir, env, timeout, cancel=None, only=None):
    """Run all named cases, or all previous failures only. Failed-first can
    never satisfy validation_ok; normal validation must still follow it.
    """
    cases = step['tests']
    known = {case['name'] for case in cases}
    chosen = set(only) if only is not None else known
    base = Path(log_dir).resolve()
    if _below(base, Path(cwd).resolve()):
        raise ValueError('The folder for the test logs must be outside the project folder')
    # Short id and name, created exclusively (V31, V4UX-24): long Windows paths stay under 260 characters.
    now, name = stamp(), safe_name(step['name'])[:LOG_LABEL]
    directory = unique_dir(base, lambda ident: f'{now}-{ident}-suite-{name}')
    summary = directory / 'summary.log'
    snapshot = directory / 'snapshot'
    result = {'name': step['name'], 'command': suite_command(step), 'exit': -1,
              'log': str(summary), 'tail': '', 'failed_tests': [], 'test_results': [],
              'focused': only is not None}
    if not chosen or not chosen <= known or _cancelled(cancel):
        result['tail'] = 'The selection of tests is not valid or was cancelled'
        summary.write_text(result['tail'], encoding='utf-8')
        return result
    try:
        _snapshot(cwd, snapshot, cancel)
    except (OSError, ValueError, RuntimeError) as ex:
        result['tail'] = f'The isolated copy is not available: {ex}'
        summary.write_text(result['tail'], encoding='utf-8')
        return result
    results = _execute([(i, c) for i, c in enumerate(cases) if c['name'] in chosen], snapshot,
                       directory, env, timeout, step.get('parallelism', 1), cancel)
    failed = [r for r in results if r['exit'] != 0]
    result['test_results'] = [{k: v for k, v in r.items() if k != 'tail'} for r in results]
    result['failed_tests'] = [r['name'] for r in failed]
    result['exit'] = 1 if failed else 0
    try:
        _remove_tree(snapshot)
    except OSError as ex:
        result['exit'] = -1
        result['tail'] = f'The isolated copy could not be removed: {ex}\n'
    complete = (len(results) == len(chosen) and all(r['complete'] for r in results)
                and not _cancelled(cancel) and result['exit'] in (0, 1))
    if not complete:
        result['exit'] = -1
    if failed and complete:
        result['progress'] = {'profile': digest(step), 'phase': 0, 'stage': 'test_suite',
                              'metric': {'kind': 'test_suite', 'ids': {digest(r['name']): 1 for r in failed}}}
    lines = [f'{"FAILED-FIRST" if only is not None else "FULL"}: {len(results)} test, {len(failed)} failed']
    for r in results:
        lines.append(f'{r["name"]}: exit={r["exit"]} · stdout={r["log"]} · stderr={r["stderr_log"]}')
        if r['exit'] != 0:
            lines.append(r['tail'])
    details = '\n'.join(lines) + '\n' + result['tail']
    summary.write_text(details, encoding='utf-8')
    result['tail'] = details[-4500:]
    return result
