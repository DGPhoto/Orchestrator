"""Read-only replay of ordered, completed FAILED pnpm validation attempts.

Run from the candidate engine checkout with `python -m tools.replay_validation_progress`.
Raw stdout/stderr and the source package.json are never modified or copied.
Use logs from one task and an unchanged script profile, in chronological order.
"""
import argparse
import json
from pathlib import Path

from orchestrator.core.validation_progress import observe, record_failure, script_profile


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--checkout', type=Path, required=True, help='checkout with the original package.json script graph')
    p.add_argument('--script', default='verify')
    p.add_argument('--attempt', nargs=4, action='append', required=True,
                   metavar=('STDOUT_LOG', 'STDERR_LOG', 'EXPECTED_STAGE', 'EXPECTED_STAGNATION'),
                   help='repeat for each completed failed attempt; expected values may be ? for report-only')
    args = p.parse_args(argv)
    if not (args.checkout / 'package.json').is_file():
        p.error('checkout must contain the original package.json')
    profile = script_profile(['pnpm', args.script], args.checkout)
    if profile['root_marker'] is None:
        p.error('script graph cannot be recognized; do not infer inner-stage progress')
    task = {'base': 'replay', 'counters': {'validation_failures': 0}}
    passed = True
    for n, (out, err, expected_stage, expected_count) in enumerate(args.attempt, 1):
        if expected_count != '?':
            try:
                expected_count = int(expected_count)
            except ValueError:
                p.error('EXPECTED_STAGNATION must be a nonnegative integer or ?')
            if expected_count < 0:
                p.error('EXPECTED_STAGNATION must be nonnegative')
        evidence = observe(profile, Path(out).read_text(encoding='utf-8-sig', errors='replace'),
                           Path(err).read_text(encoding='utf-8-sig', errors='replace'))
        result = {'name': args.script, 'command': 'pnpm ' + args.script, 'exit': 1, 'progress': evidence}
        count, total, reason = record_failure(task, [result], 'replay')
        metric = evidence.get('metric')
        ok = (expected_stage in ('?', evidence['stage']) and expected_count in ('?', count))
        passed &= ok
        print(json.dumps({'attempt': n, 'stage': evidence['stage'], 'phase': evidence['phase'],
                          'diagnostic_count': sum(metric['ids'].values()) if metric else None,
                          'stagnation': count, 'failed_attempts': total, 'reason': reason, 'matches_expected': ok}))
    return 0 if passed else 1


if __name__ == '__main__':
    raise SystemExit(main())
