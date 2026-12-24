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
                log.info('REPORT', f'{path.name} di nuovo aggiornato', event='report_ok')
            return True
        except OSError as ex:
            last = ex
    try:
        tmp.unlink(missing_ok=True)
    except OSError:
        pass
    if not _failing.get(str(path)) and log:
        log.warn('REPORT', f'AVVISO non fatale: {path.name} non aggiornato, resta la versione precedente ({last})', event='report_failed')
    _failing[str(path)] = True
    return False


def fmt_hours(seconds):
    return f'{(seconds or 0) / 3600:.1f} h'


def progress_md(svc, plan, tstates, display, questions, services, now):
    lines = [f"# Avanzamento – {svc.get('project_name', '')}", '',
             f"Aggiornato: {iso(now)} · stato orchestratore: **{svc.get('status')}** · piano rev. {(svc.get('plan') or {}).get('rev', '-')}", '']
    if svc.get('config_reload_pending'):
        lines += [svc['config_reload_pending']['message'], '']
    waiting = svc.get('waiting_tasks') or []  # le decisioni dello scheduler: qui non si ricalcola nulla
    if waiting:
        lines += [f'## Ready tasks that cannot start yet: {len(waiting)}', '', *(f'- {w}' for w in waiting), '']
    c = svc.get('counters', {})
    lines += ['## Tempi', '', f"- Sviluppo effettivo: {fmt_hours(c.get('development_seconds'))}",
              f"- Validazione: {fmt_hours(c.get('validation_seconds'))} · review: {fmt_hours(c.get('review_seconds'))} · integrazione: {fmt_hours(c.get('integration_seconds'))}",
              f"- Attesa quote: {fmt_hours(c.get('wait_quota_seconds'))} · attesa decisioni: {fmt_hours(c.get('wait_human_seconds'))}",
              f"- Review eseguite: {c.get('reviews', 0)} · sessioni agenti: {sum((c.get('sessions') or {}).values())} · costo dichiarato: {c.get('cost_usd', 0):.2f} USD", '']
    by_stream = {}
    for t in plan.get('tasks', []):
        by_stream.setdefault(t.get('stream', '-'), []).append(t)
    lines += ['## Task', '']
    for stream, ts in by_stream.items():
        lines += [f'### {stream}', '', '| Task | Priorità | Stato | Dettaglio |', '| --- | --- | --- | --- |']
        for t in ts:
            st, why = display[t['id']]
            lines.append(f"| {t['id']} {t['title']} | {t.get('priority', '')} | {st} | {why.replace('|', '/')[:200]} |")
        lines.append('')
    done = [(t, tstates[t['id']]) for t in plan.get('tasks', []) if tstates.get(t['id'], {}).get('status') == 'DONE']
    lines += ['## Completati', '']
    if not done:
        lines.append('Nessun task completato.')
    for t, s in done:
        lines += [f"### {t['id']} – {t['title']}", '',
                  f"- Integrato: `{s.get('integrated_sha')}` in {t['integration_branch']} il {display_timestamp(s.get('done_at'))}",
                  f"- SHA approvato dal gate: `{s.get('last_review')}` · gate: {s.get('gate_file') or '-'}",
                  f"- Validazione: {', '.join(str(v.get('name') or v.get('command')) + '=' + str(v.get('exit')) for v in s.get('validation', [])) or '-'}",
                  f"- Limitazioni residue: {s.get('residual') or 'vedere il gate'}", '']
    open_q = [q for q in questions if q['status'] == 'open']
    lines += ['', f'## Domande aperte: {len(open_q)} (vedi QUESTIONS.md)', '']
    for q in open_q:
        lines.append(f"- {q['id']} · {q.get('task') or '-'} · per {q['recipient']}: {q['problem'][:160]}")
    lines += ['', '## Servizi', '']
    for sid, s in sorted(services.items()):
        nxt = f" · prossimo tentativo {iso(s['next_attempt'])}" if s.get('next_attempt') else ''
        lines.append(f"- {sid}: {s['status']}{nxt}{' · ' + s['reason'] if s.get('reason') else ''}")
    return '\n'.join(lines) + '\n'


def dashboard_html(svc, plan, tstates, display, questions, services, events, now, running):
    e = lambda x: html.escape(str(x if x is not None else ''))  # noqa: E731
    rows = []
    for t in plan.get('tasks', []):
        s = tstates.get(t['id'], {})
        st, why = display[t['id']]
        live = ' (in corso)' if t['id'] in running else ''
        ev = ''.join(f"<div>{e(v.get('name') or v.get('command'))}: {e(v.get('exit'))}</div>" for v in s.get('validation', []))
        rows.append('<tr>' + ''.join(f'<td>{x}</td>' for x in (
            e(t['id']), e(t['title']), e(t.get('stream')), e(t.get('priority')), e(st) + e(live), e((s.get('step') or ''))
            , e((s.get('expected_head') or '')[:12]), e(s.get('verdict') or ''), ev, e(why[:300]))) + '</tr>')
    q_rows = ''.join(f"<li><b>{e(q['id'])}</b> {e(q.get('task') or '-')} → {e(q['recipient'])}: {e(q['problem'][:300])}</li>"
                     for q in questions if q['status'] == 'open') or '<li>Nessuna</li>'
    s_rows = ''.join(f"<tr><td>{e(k)}</td><td>{e(v['status'])}</td><td>{e(iso(v['next_attempt']) if v.get('next_attempt') else '')}</td><td>{e(v.get('reason') or '')}</td></tr>"
                     for k, v in sorted(services.items()))
    ev_rows = ''.join(f"<div class=ev>{e(display_timestamp(r.get('ts')))} {e(r.get('level'))} {e(r.get('task') or r.get('component'))} {e(r.get('message'))}</div>" for r in events)
    c = svc.get('counters', {})
    reason = (svc.get('status_reason') or '').split('\n', 1)[0]
    waiting = ''.join(f'<li>{e(w)}</li>' for w in svc.get('waiting_tasks') or [])
    if waiting:
        waiting = f'<h2>Ready tasks that cannot start yet</h2><ul>{waiting}</ul>\n'
    return f"""<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="15"><meta name="viewport" content="width=device-width">
<title>Orchestratore – {e(svc.get('project_name'))}</title>
<style>body{{font:14px system-ui;margin:1rem;color:#222}}table{{border-collapse:collapse;width:100%}}td,th{{padding:.4rem;border-bottom:1px solid #ddd;text-align:left;vertical-align:top}}th{{background:#f0f0f0}}.ev{{font:12px ui-monospace,monospace;white-space:pre-wrap}}.s{{font-size:1.2rem}}</style>
<h1>{e(svc.get('project_name'))}</h1>
<p class=s>Stato: <b>{e(svc.get('status'))}</b> · {e(reason)} · {e(iso(now))} · heartbeat pid {e(svc.get('pid'))}</p>
<p>Sviluppo effettivo {fmt_hours(c.get('development_seconds'))} · attesa quote {fmt_hours(c.get('wait_quota_seconds'))} · attesa decisioni {fmt_hours(c.get('wait_human_seconds'))} · review {e(c.get('reviews', 0))}</p>
{waiting}<h2>Task</h2><table><tr><th>ID</th><th>Titolo</th><th>Area</th><th>Pr.</th><th>Stato</th><th>Passo</th><th>SHA</th><th>Gate</th><th>Validazione</th><th>Motivo</th></tr>{''.join(rows)}</table>
<h2>Domande aperte</h2><ul>{q_rows}</ul>
<h2>Servizi</h2><table><tr><th>Servizio</th><th>Stato</th><th>Prossimo tentativo</th><th>Motivo</th></tr>{s_rows}</table>
<h2>Ultimi eventi</h2>{ev_rows}
"""
