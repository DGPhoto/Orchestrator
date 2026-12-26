"""Rappresentazioni leggibili dello stato ufficiale: PROGRESS.md e dashboard.html.

Accessorie al motore (v2 rc3.1): un errore di scrittura non interrompe mai il coordinatore;
si conserva la versione precedente e si avvisa una sola volta.
"""
import html
import os

from .util import display_timestamp, iso

_failing = {}


def write_tolerant(path, text, log=None, attempts=3):
    tmp = path.with_name(path.name + '.tmp')
    last = None
    n = 1 if _failing.get(str(path)) else attempts
    for _ in range(n):
        try:
            tmp.write_text(text, encoding='utf-8')
            os.replace(tmp, path)
            if _failing.pop(str(path), None) and log:
                log.info('REPORT', f'{path.name} updated again', event='report_ok')
            return True
        except OSError as ex:
            last = ex
    try:
        tmp.unlink(missing_ok=True)
    except OSError:
        pass
    if not _failing.get(str(path)) and log:
        log.warn('REPORT', f'Not serious: {path.name} not updated, the earlier version stays ({last})', event='report_failed')
    _failing[str(path)] = True
    return False


def fmt_hours(seconds):
    return f'{(seconds or 0) / 3600:.1f} h'


def progress_md(svc, plan, tstates, display, questions, services, now):
    lines = [f"# Progress – {svc.get('project_name', '')}", '',
             f"Updated: {iso(now)} · Orkestrator status: **{svc.get('status')}** · plan revision {(svc.get('plan') or {}).get('rev', '-')}", '']
    if svc.get('config_reload_pending'):
        lines += [svc['config_reload_pending']['message'], '']
    waiting = svc.get('waiting_tasks') or []  # le decisioni dello scheduler: qui non si ricalcola nulla
    if waiting:
        lines += [f'## Ready tasks that cannot start yet: {len(waiting)}', '', *(f'- {w}' for w in waiting), '']
    c = svc.get('counters', {})
    lines += ['## Times', '', f"- Development: {fmt_hours(c.get('development_seconds'))}",
              f"- Checks: {fmt_hours(c.get('validation_seconds'))} · review: {fmt_hours(c.get('review_seconds'))} · merge: {fmt_hours(c.get('integration_seconds'))}",
              f"- Waiting for usage limits: {fmt_hours(c.get('wait_quota_seconds'))} · waiting for decisions: {fmt_hours(c.get('wait_human_seconds'))}",
              f"- Reviews done: {c.get('reviews', 0)} · AI sessions: {sum((c.get('sessions') or {}).values())} · declared cost: {c.get('cost_usd', 0):.2f} USD", '']
    by_stream = {}
    for t in plan.get('tasks', []):
        by_stream.setdefault(t.get('stream', '-'), []).append(t)
    lines += ['## Tasks', '']
    for stream, ts in by_stream.items():
        lines += [f'### {stream}', '', '| Task | Priority | Status | Details |', '| --- | --- | --- | --- |']
        for t in ts:
            st, why = display[t['id']]
            lines.append(f"| {t['id']} {t['title']} | {t.get('priority', '')} | {st} | {why.replace('|', '/')[:200]} |")
        lines.append('')
    done = [(t, tstates[t['id']]) for t in plan.get('tasks', []) if tstates.get(t['id'], {}).get('status') == 'DONE']
    lines += ['## Completed', '']
    if not done:
        lines.append('No task completed yet.')
    for t, s in done:
        lines += [f"### {t['id']} – {t['title']}", '',
                  f"- Merged: `{s.get('integrated_sha')}` into {t['integration_branch']} on {display_timestamp(s.get('done_at'))}",
                  f"- Version approved by the review: `{s.get('last_review')}` · review: {s.get('gate_file') or '-'}",
                  f"- Checks: {', '.join(str(v.get('name') or v.get('command')) + '=' + str(v.get('exit')) for v in s.get('validation', [])) or '-'}",
                  f"- Known limits: {s.get('residual') or 'see the review'}", '']
    open_q = [q for q in questions if q['status'] == 'open']
    lines += ['', f'## Open questions: {len(open_q)} (see QUESTIONS.md)', '']
    for q in open_q:
        lines.append(f"- {q['id']} · {q.get('task') or '-'} · for {q['recipient']}: {q['problem'][:160]}")
    lines += ['', '## Services', '']
    for sid, s in sorted(services.items()):
        nxt = f" · next attempt {iso(s['next_attempt'])}" if s.get('next_attempt') else ''
        lines.append(f"- {sid}: {s['status']}{nxt}{' · ' + s['reason'] if s.get('reason') else ''}")
    return '\n'.join(lines) + '\n'


def dashboard_html(svc, plan, tstates, display, questions, services, events, now, running):
    e = lambda x: html.escape(str(x if x is not None else ''))  # noqa: E731
    rows = []
    for t in plan.get('tasks', []):
        s = tstates.get(t['id'], {})
        st, why = display[t['id']]
        live = ' (running)' if t['id'] in running else ''
        ev = ''.join(f"<div>{e(v.get('name') or v.get('command'))}: {e(v.get('exit'))}</div>" for v in s.get('validation', []))
        rows.append('<tr>' + ''.join(f'<td>{x}</td>' for x in (
            e(t['id']), e(t['title']), e(t.get('stream')), e(t.get('priority')), e(st) + e(live), e((s.get('step') or ''))
            , e((s.get('expected_head') or '')[:12]), e(s.get('verdict') or ''), ev, e(why[:300]))) + '</tr>')
    q_rows = ''.join(f"<li><b>{e(q['id'])}</b> {e(q.get('task') or '-')} → {e(q['recipient'])}: {e(q['problem'][:300])}</li>"
                     for q in questions if q['status'] == 'open') or '<li>None</li>'
    s_rows = ''.join(f"<tr><td>{e(k)}</td><td>{e(v['status'])}</td><td>{e(iso(v['next_attempt']) if v.get('next_attempt') else '')}</td><td>{e(v.get('reason') or '')}</td></tr>"
                     for k, v in sorted(services.items()))
    ev_rows = ''.join(f"<div class=ev>{e(display_timestamp(r.get('ts')))} {e(r.get('level'))} {e(r.get('task') or r.get('component'))} {e(r.get('message'))}</div>" for r in events)
    c = svc.get('counters', {})
    reason = (svc.get('status_reason') or '').split('\n', 1)[0]
    waiting = ''.join(f'<li>{e(w)}</li>' for w in svc.get('waiting_tasks') or [])
    if waiting:
        waiting = f'<h2>Ready tasks that cannot start yet</h2><ul>{waiting}</ul>\n'
    return f"""<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="15"><meta name="viewport" content="width=device-width">
<title>Orkestrator – {e(svc.get('project_name'))}</title>
<style>body{{font:14px system-ui;margin:1rem;color:#222}}table{{border-collapse:collapse;width:100%}}td,th{{padding:.4rem;border-bottom:1px solid #ddd;text-align:left;vertical-align:top}}th{{background:#f0f0f0}}.ev{{font:12px ui-monospace,monospace;white-space:pre-wrap}}.s{{font-size:1.2rem}}</style>
<h1>{e(svc.get('project_name'))}</h1>
<p class=s>Status: <b>{e(svc.get('status'))}</b> · {e(reason)} · {e(iso(now))} · heartbeat pid {e(svc.get('pid'))}</p>
<p>Development {fmt_hours(c.get('development_seconds'))} · waiting for usage limits {fmt_hours(c.get('wait_quota_seconds'))} · waiting for decisions {fmt_hours(c.get('wait_human_seconds'))} · reviews {e(c.get('reviews', 0))}</p>
{waiting}<h2>Tasks</h2><table><tr><th>ID</th><th>Title</th><th>Area</th><th>Pr.</th><th>Status</th><th>Step</th><th>Version</th><th>Review</th><th>Checks</th><th>Reason</th></tr>{''.join(rows)}</table>
<h2>Open questions</h2><ul>{q_rows}</ul>
<h2>Services</h2><table><tr><th>Service</th><th>Status</th><th>Next attempt</th><th>Reason</th></tr>{s_rows}</table>
<h2>Latest events</h2>{ev_rows}
"""
