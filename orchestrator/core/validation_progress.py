"""Conservative, monotone validation-progress evidence (never a promotion gate).

Only completed outer steps, observed entry into a later stage of a known serial
pnpm script, or a strict reduction of identifiable diagnostics or a supported
complete Bash suite summary count as progress.
Changed prose, exit codes, line numbers and a return to a previous best do not.
"""
import hashlib
import json
import re
from collections import Counter
from pathlib import Path


ANSI = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')
# Deliberately narrow grammar. Unknown shell constructs get no inner-stage credit.
SIMPLE = re.compile(r'[\w./:@=+ -]+', re.ASCII)
TS_ERROR = re.compile(r'^(.+?)(?:\(\d+,\d+\):\s*|:\d+:\d+\s*-\s*)error\s+(TS\d+):\s*(.+)$', re.M)
BIOME_HEADER = re.compile(r'^(.+?)[ \t]+(format|(?:lint|assist)/[\w/.-]+)(?:[ \t]+.*?)?[ \t]+━{3,}', re.M)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':')).encode('utf-8')).hexdigest()


def normalized(text):
    return ANSI.sub('', text or '').replace('\r\n', '\n').replace('\r', '\n')


def executable(name):
    name = name.replace('\\', '/').rsplit('/', 1)[-1].lower()
    return re.sub(r'\.(?:cmd|bat|exe)$', '', name)


def tool_kind(args):
    if not args:
        return None
    if executable(args[0]) in ('pnpm', 'npm') and len(args) > 2 and args[1] == 'exec':
        args = args[2:]
    return {'tsc': 'tsc', 'biome': 'biome', 'vitest': 'vitest', 'bash': 'bash_summary'}.get(executable(args[0]))


def pnpm_script(args):
    if not args or executable(args[0]) != 'pnpm':
        return None
    rest = args[1:]
    if rest and rest[0] == 'run':
        rest = rest[1:]
    if len(rest) == 1 and re.fullmatch(r'[\w:.-]+', rest[0]) and not rest[0].startswith('-'):
        return rest[0]
    return None


def script_profile(command, cwd):
    """Describe a direct tool, or a restricted pnpm serial script graph.

    Capture before execution and compare again after. Never execute or expand
    shell substitutions here. Duplicate bodies, recursion, metacharacters,
    unsupported syntax and ambiguous child commands disable inner evidence.
    """
    basic = {'signature': digest(command), 'kind': tool_kind(command), 'stages': [], 'root_marker': None}
    script = pnpm_script(command)
    if not script:
        return basic
    try:
        scripts = json.loads((Path(cwd) / 'package.json').read_text(encoding='utf-8-sig'))['scripts']
        if not isinstance(scripts, dict) or script not in scripts:
            return basic
        stages = []
        used = {}

        def visit(name, ancestors):
            if name in ancestors or len(ancestors) >= 8 or name in used or len(used) >= 64:
                raise ValueError('ambiguous or recursive script')
            body = scripts[name]
            if not isinstance(body, str) or len(body) > 8192 or '\n' in body or '\r' in body:
                raise ValueError('unsupported body')
            commands = [' '.join(x.split()) for x in body.split('&&')]
            if not commands or any(not x or not SIMPLE.fullmatch(x) for x in commands):
                raise ValueError('not a simple serial command chain')
            marker = ' '.join(body.split())
            if marker in used.values():
                raise ValueError('ambiguous lifecycle marker')
            used[name] = marker
            # A script entry proves only that the preceding && commands have
            # passed. Its own first command may still fail.
            if ancestors:
                stages.append({'name': name, 'marker': marker, 'kind': tool_kind(commands[0].split())})
            for item in commands:
                args = item.split()
                child = pnpm_script(args)
                if child in scripts:
                    visit(child, ancestors + (name,))
                elif executable(args[0]) == 'pnpm' and child is not None:
                    # No inference from ambiguous builtins or unknown scripts.
                    raise ValueError('unknown child script')
            return tool_kind(commands[0].split())

        kind = visit(script, ())
        return {'signature': digest([command, used]), 'kind': kind, 'stages': stages, 'root_marker': used[script]}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return basic


def _diagnostic_ids(pattern, identity, streams):
    """Deduplicate mirrored records, not distinct occurrences at other locations.

    Use a multiset union across channels before discarding source locations.
    Repeated identical records in one channel retain their multiplicity.
    """
    records = Counter()
    for stream in streams:
        occurrences = Counter((m.group(0).strip(), identity(*m.groups()))
                              for m in pattern.finditer(stream))
        records |= occurrences
    ids = Counter()
    for (_, key), count in records.items():
        ids[key] += count
    return ids


def diagnostics(kind, text, stderr=''):
    """Complete, identifiable diagnostics only; store hashes, not raw messages.

    Parse each normalized stream separately (never manufacture a record across
    the stream boundary). Identical summaries may be mirrored; contradictory
    summaries or incomplete diagnostic coverage give no metric.
    """
    streams = (normalized(text), normalized(stderr))
    if kind == 'tsc':
        ids = _diagnostic_ids(TS_ERROR, lambda p, code, msg:
                              digest([p.replace('\\', '/').strip(), code, ' '.join(msg.split())]), streams)
        summaries = {int(n) for stream in streams for n in re.findall(
            r'(?m)^\s*Found (\d+) errors?\b[^\n]*$', stream)}
        if summaries and summaries != {sum(ids.values())}:
            return None
    elif kind == 'biome':
        ids = _diagnostic_ids(BIOME_HEADER, lambda p, rule:
                              digest([re.sub(r':\d+(?::\d+)?$', '', p.strip()).replace('\\', '/'), rule]), streams)
        summaries = {int(n) for stream in streams for n in re.findall(
            r'(?m)^\s*Found (\d+) errors?\.?\s*$', stream)}
        if summaries != {sum(ids.values())}:
            return None
    elif kind == 'vitest':
        summaries = set()
        for stream in streams:
            for line, total in re.findall(r'(?m)^\s*Tests\s+(.+?)\s*\((\d+)\)\s*$', stream):
                counts = {name: int(n) for n, name in re.findall(r'(\d+)\s+(failed|passed|skipped)\b', line)}
                summaries.add((counts.get('failed', 0), counts.get('passed', 0),
                               counts.get('skipped', 0), int(total)))
        if len(summaries) != 1:
            return None
        failed, passed, skipped, total = summaries.pop()
        if failed < 1 or failed + passed + skipped != total:
            return None
        ids = sorted({digest(' '.join(x.replace('\\', '/').split())) for stream in streams
                      for x in re.findall(r'(?m)^[ \t]*FAIL[ \t]{2,}([^\n]+)$', stream)})
        if len(ids) != failed or len(ids) > 2000:
            return None
        return {'kind': kind, 'ids': dict(Counter(ids)), 'total': total, 'passed': passed, 'skipped': skipped}
    elif kind == 'bash_summary':
        # C30: trusted Bash validation suites may emit a single terminal
        # aggregate summary, on either stream. A duplicate across channels
        # is harmless; multiple records on a channel or disagreement are not.
        summaries = set()
        for stream in streams:
            matches = re.findall(r'(?m)^\s*==[ \t]+([0-9]{1,9})[ \t]+OK,[ \t]+([0-9]{1,9})[ \t]+FAIL(?:[ \t]+==)?[ \t]*$', stream)
            if len(matches) > 1:
                return None
            summaries.update((int(ok), int(fail)) for ok, fail in matches)
        if len(summaries) != 1:
            return None
        passed, failed = summaries.pop()
        if failed < 1:
            return None
        return {'kind': kind, 'passed': passed, 'failed': failed, 'total': passed + failed}
    else:
        return None
    if not ids or sum(ids.values()) > 2000:
        return None
    return {'kind': kind, 'ids': dict(ids)}


def observe(profile, stdout, stderr, *, complete=True):
    streams = [normalized(stdout).splitlines(), normalized(stderr).splitlines()]
    stages = profile['stages']
    root = profile['root_marker']
    phase = 0
    evidence = {'profile': profile['signature'], 'phase': 0, 'stage': 'initial'}
    starts = [0, 0]
    if root is not None:
        # pnpm can announce lifecycle commands on either channel (Windows often
        # uses stderr). The files do not preserve cross-channel chronology.
        # Require the entire serial prefix, with nondecreasing order on EACH
        # channel; do not concatenate stdout followed by stderr as a timeline.
        markers = {root: 0, **{s['marker']: i for i, s in enumerate(stages, 1)}}
        seen = set()
        last_phases = [-1, -1]
        for channel, lines in enumerate(streams):
            for i, line in enumerate(lines):
                m = re.fullmatch(r'\s*[>$]\s+(.+?)\s*', line)
                marker = ' '.join(m.group(1).split()) if m else None
                if marker not in markers:
                    continue
                at = markers[marker]
                if at < last_phases[channel]:
                    # A second execution, out-of-order marker or contradictory
                    # evidence: cannot safely establish an inner-stage prefix.
                    return evidence
                if at > last_phases[channel]:
                    starts[channel] = i + 1
                last_phases[channel] = at
                seen.add(at)
        if not seen or seen != set(range(max(seen) + 1)):
            return evidence
        phase = max(seen)
        evidence.update(phase=phase, stage=stages[phase - 1]['name'] if phase else 'initial')
        kind = stages[phase - 1]['kind'] if phase else profile['kind']
        earlier = [profile['kind']] + [s['kind'] for s in stages[:max(0, phase - 1)]] if phase else []
        # With repeated invocations of the same diagnostic tool, an unmarked
        # channel may contain a previous phase's errors. Don't award a metric
        # if we cannot distinguish those outputs. Stage evidence is still valid.
        if kind in earlier and any(last_phases[i] != phase and streams[i][starts[i]:]
                                   for i in range(2)):
            return evidence
    else:
        kind = profile['kind']
    if complete:
        evidence['metric'] = diagnostics(kind, *('\n'.join(lines[start:])
                                                  for lines, start in zip(streams, starts)))
    return evidence


def smaller(old, new):
    if not old or not new or old['kind'] != new['kind']:
        return False
    if old['kind'] == 'vitest' and (new['total'] < old['total'] or new['skipped'] > old['skipped'] or new['passed'] < old['passed']):
        return False
    if old['kind'] == 'bash_summary':
        # This is count-based evidence only, not proof of test identity.
        # Do not reward suites that run fewer checks or lose passing checks.
        return (new['failed'] < old['failed'] and new['total'] >= old['total']
                and new['passed'] >= old['passed'])
    a, b = old['ids'], new['ids']
    return sum(b.values()) < sum(a.values()) and all(n <= a.get(key, 0) for key, n in b.items())


def snapshot(results):
    prefix = 0
    for result in results:
        if result['exit'] != 0:
            return {'prefix': result.get('validation_prefix', prefix) if result.get('focused') else prefix,
                    'focused': bool(result.get('focused')), 'step': [result.get('name'), result.get('command')],
                    **(result.get('progress') or {'profile': None, 'phase': 0, 'stage': 'unknown'})}
        prefix += 1
    # Empty/misconfigured/incomplete validation must not gain retry credit.
    return {'prefix': 0, 'step': None, 'profile': None, 'phase': 0, 'stage': 'unknown'}


def record_failure(task_state, results, mandate):
    """Mutate persistent task-local state. Return (stagnation, total, reason).

    The best observation never moves backwards. A new approved mandate or
    integration base opens a fresh episode. RC7 counters cannot prove stagnation:
    record them for audit and establish an RC8 baseline on the first failure.
    Existing BLOCKED states are not automatically reopened by this function.
    """
    counters = task_state['counters']
    current = snapshot(results)
    context = [mandate, task_state.get('base')]
    record = task_state.get('validation_progress')
    previous_count = counters.get('validation_failures', 0)
    counters['validation_failure_total'] = counters.get('validation_failure_total', 0) + 1
    if not record or record.get('context') != context:
        record = {'context': context, 'best': current, 'last': current,
                  'attempts': 1, 'legacy_or_previous_count': previous_count}
        count, reason = 1, 'baseline'
    else:
        best = record['best']
        improved = False
        comparable = (current['prefix'] == best['prefix'] and current['step'] == best['step']
                      and current['profile'] == best['profile'] and current['profile'] is not None)
        if not current.get('focused') and current['prefix'] > best['prefix']:
            improved, reason = True, 'outer_step'
        elif comparable and current['phase'] > best['phase']:
            improved, reason = True, 'inner_stage'
        elif comparable and current['phase'] == best['phase'] and smaller(best.get('metric'), current.get('metric')):
            improved, reason = True, 'fewer_diagnostics'
        else:
            reason = ('regression' if current['prefix'] < best['prefix'] or
                      (comparable and current['phase'] < best['phase']) else 'no_new_progress')
        if improved:
            record['best'] = current
            count = 0
        else:
            count = previous_count + 1
            # Learning the first measurable metric is not a success in itself.
            if comparable and current['phase'] == best['phase'] and not best.get('metric') and current.get('metric'):
                best['metric'] = current['metric']
        record['last'] = current
        record['attempts'] += 1
    failed = results[-1] if results else {}
    evidence = {key: failed.get(key, '') for key in ('command', 'log', 'tail')}
    evidence['attempt'] = record['attempts']
    if record['best'] is current:
        record['best_log'] = evidence
    record['recent_logs'] = (record.get('recent_logs', []) + [evidence])[-3:]
    record['reason'] = reason
    task_state['validation_progress'] = record
    counters['validation_failures'] = count
    return count, counters['validation_failure_total'], reason


def clear_progress(task_state):
    task_state.pop('validation_progress', None)
    task_state['counters']['validation_failures'] = 0
