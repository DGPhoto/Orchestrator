"""Measure unchanged H3 end-to-end test across disposable engine checkouts.

Run from any checkout: python tools/benchmark_h3.py --tree ../rc7 --tree ../rc81
    --tree . --runs 10 --output ../h3-results.json
Each sample uses a fresh Python process and the test's own temporary instance.
The original H3 timeout and assertions are untouched. No real agents/instances.
"""
import argparse
import functools
import json
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import threading
import time
import unittest

TEST = 'test_review_fixes.Concurrency.test_h3_threaded_end_to_end_with_parallel_workers'


def child(tree):
    os.chdir(tree)
    sys.path[:0] = [str(tree), str(tree / 'tests')]
    from orchestrator.core import procs, validation
    from orchestrator.core.gitops import Git
    from orchestrator.core.pipeline import Pipeline
    from orchestrator.core.service import Service
    from orchestrator.core.state import Store

    metrics = {}
    lock = threading.Lock()
    main = threading.get_ident()

    def instrument(cls, name):
        original = getattr(cls, name)

        @functools.wraps(original)
        def timed(*args, **kwargs):
            start = time.perf_counter()
            try:
                return original(*args, **kwargs)
            finally:
                elapsed = time.perf_counter() - start
                key = cls.__name__ + '.' + name + ('/main' if threading.get_ident() == main else '/workers')
                with lock:
                    row = metrics.setdefault(key, {'calls': 0, 'seconds': 0.0})
                    row['calls'] += 1
                    row['seconds'] += elapsed
        setattr(cls, name, timed)

    for cls, methods in ((Git, ('_run_result', 'rc')),
                         (Pipeline, ('contains',)), (Service, ('_tick', 'reports', 'refresh_process_holds')),
                         (Store, ('save_service', 'put')),
                         (procs, ('resolve_command',)),
                         (validation, ('script_profile', 'observe'))):
        for method in methods:
            # rc7 predates the validation-progress functions.
            if hasattr(cls, method):
                instrument(cls, method)
    start = time.perf_counter()
    result = unittest.TextTestRunner(verbosity=2, stream=sys.stderr).run(
        unittest.defaultTestLoader.loadTestsFromName(TEST))
    elapsed = time.perf_counter() - start
    print(json.dumps({'passed': result.wasSuccessful() and result.testsRun == 1 and not result.skipped,
                      'wall_seconds': elapsed, 'metrics': metrics}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tree', action='append', type=Path, required=True)
    parser.add_argument('--runs', type=int, default=10)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--child', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.runs < 1:
        parser.error('--runs must be positive')
    trees = [p.resolve() for p in args.tree]
    if args.child:
        child(trees[0])
        return
    if args.output is None:
        parser.error('--output is required')
    if len(set(trees)) != len(trees):
        parser.error('duplicate tree')
    output = args.output.resolve()
    data = {'platform': platform.platform(), 'python': sys.version, 'test': TEST, 'samples': []}
    for tree in trees:
        if not (tree / 'tests' / 'test_review_fixes.py').is_file():
            parser.error(f'not an engine checkout: {tree}')
    # Interleave revisions to avoid attributing machine warming to one revision.
    for run in range(args.runs):
        for tree in trees:
            start = time.perf_counter()
            try:
                p = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--child',
                                    '--tree', str(tree)], text=True, encoding='utf-8', errors='replace',
                                   capture_output=True, timeout=180)
                try:
                    row = json.loads(p.stdout.splitlines()[-1])
                except (ValueError, IndexError):
                    row = {'passed': False, 'wall_seconds': time.perf_counter() - start}
                row['passed'] = bool(row.get('passed')) and p.returncode == 0
                row['stderr'] = p.stderr
            except subprocess.TimeoutExpired:
                row = {'passed': False, 'wall_seconds': time.perf_counter() - start,
                       'stderr': 'benchmark outer timeout (180 seconds); H3 unchanged'}
            row.update(tree=str(tree), run=run + 1)
            data['samples'].append(row)
            output.write_text(json.dumps(data, indent=2), encoding='utf-8')
            print(f'{tree.name} #{run+1}: {row["wall_seconds"]:.2f}s {"PASS" if row["passed"] else "FAIL"}',
                  flush=True)
    for tree in trees:
        rows = [r for r in data['samples'] if r['tree'] == str(tree)]
        print(f'{tree}: {sum(r["passed"] for r in rows)}/{len(rows)} passed; '
              f'median {statistics.median(r["wall_seconds"] for r in rows):.2f}s')
    if not all(r['passed'] for r in data['samples']):
        sys.exit(1)


if __name__ == '__main__':
    main()
