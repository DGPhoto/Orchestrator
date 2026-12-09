"""Registro delle domande agli esseri umani: questions.json (strutturato) e QUESTIONS.md (leggibile).

Una domanda blocca soltanto il task interessato. Le domande identiche aperte per lo stesso task
non si duplicano; le risposte si registrano mentre il servizio è in esecuzione.
"""
import hashlib
import re

from .util import iso, read_json, write_json, write_text_atomic

OPEN, ANSWERED, WITHDRAWN = 'open', 'answered', 'withdrawn'


def fingerprint(task, kind, text):
    norm = re.sub(r'\s+', ' ', re.sub(r'[0-9a-f]{12,40}', '<sha>', (text or '').lower()))[:600]
    return hashlib.sha256(f'{task}|{kind}|{norm}'.encode('utf-8')).hexdigest()[:16]


class Questions:
    def __init__(self, instance_dir, clock, project_id):
        self.dir = instance_dir / 'questions'
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / 'questions.json'
        self.md_path = instance_dir / 'QUESTIONS.md'
        self.clock = clock
        self.project = project_id
        self.data = read_json(self.path, {'next': 1, 'items': []})

    def save(self):
        write_json(self.path, self.data)
        self.render()

    def items(self, status=None):
        return [q for q in self.data['items'] if status is None or q['status'] == status]

    def get(self, qid):
        return next((q for q in self.data['items'] if q['id'] == qid), None)

    def open_for(self, task):
        return [q for q in self.items(OPEN) if q.get('task') == task]

    def ask(self, *, task, recipient, problem, context='', alternatives=None, recommendation='',
            consequences='', blocked=None, kind='decision', phase=None, branch=None, sha=None, category='technical'):
        """Restituisce (domanda, nuova). Nessun duplicato per problemi invariati."""
        fp = fingerprint(task, kind, problem)
        for q in self.items(OPEN):
            if q.get('fingerprint') == fp:
                return q, False
        q = {'id': f"Q-{self.data['next']:03d}", 'created': iso(self.clock.now()), 'project': self.project,
             'task': task, 'recipient': recipient, 'category': category, 'kind': kind, 'problem': problem[:6000],
             'context': context[:4000], 'alternatives': alternatives or [], 'recommendation': recommendation[:2000],
             'consequences': consequences[:2000], 'blocked_tasks': blocked or ([task] if task else []),
             'phase': phase, 'branch': branch, 'sha': sha, 'status': OPEN, 'answer': None, 'answered_by': None,
             'answered_at': None, 'decision': None, 'fingerprint': fp}
        self.data['next'] += 1
        self.data['items'].append(q)
        self.save()
        return q, True

    def answer(self, qid, who, text, decision=None):
        q = self.get(qid)
        if q is None:
            raise KeyError(qid)
        q.update(status=ANSWERED, answer=text, answered_by=who, answered_at=iso(self.clock.now()),
                 decision=decision or text)
        self.save()
        return q

    def withdraw(self, qid, reason):
        q = self.get(qid)
        if q and q['status'] == OPEN:
            q.update(status=WITHDRAWN, decision=reason, answered_at=iso(self.clock.now()))
            self.save()

    def render(self):
        lines = ['# Domande aperte e decisioni', '',
                 'Generato dall\'orchestratore: non modificare a mano. Per rispondere usare il comando `answer`.', '']
        opens = self.items(OPEN)
        lines.append(f'## Aperte ({len(opens)})')
        lines.append('')
        if not opens:
            lines.append('Nessuna domanda aperta.')
            lines.append('')
        for q in opens:
            lines += [f"### {q['id']} · {q.get('task') or '-'} · per {q['recipient']}", '',
                      f"- Creata: {q['created']} · fase {q.get('phase') or '-'} · branch {q.get('branch') or '-'} · SHA {(q.get('sha') or '-')[:12]}",
                      f"- Task bloccati: {', '.join(q.get('blocked_tasks') or []) or '-'}", '',
                      '**Problema**', '', q['problem'], '']
            if q.get('context'):
                lines += ['**Contesto**', '', q['context'], '']
            if q.get('alternatives'):
                lines += ['**Alternative**', ''] + [f'- {a}' for a in q['alternatives']] + ['']
            if q.get('recommendation'):
                lines += ['**Raccomandazione**', '', q['recommendation'], '']
            if q.get('consequences'):
                lines += ['**Conseguenze**', '', q['consequences'], '']
        done = [q for q in self.data['items'] if q['status'] != OPEN][-50:]
        lines += [f'## Risolte (ultime {len(done)})', '']
        for q in reversed(done):
            lines.append(f"- {q['id']} · {q.get('task') or '-'} · {q['status']} da {q.get('answered_by') or '-'} il {q.get('answered_at')}: {(q.get('decision') or '')[:300]}")
        try:
            write_text_atomic(self.md_path, '\n'.join(lines) + '\n')
        except OSError:
            pass  # rappresentazione accessoria: il registro JSON resta la fonte
