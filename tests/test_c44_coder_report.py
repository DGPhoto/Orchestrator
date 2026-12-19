"""C44 – rapporto di sviluppo nel prompt del gate."""
import hashlib

from helpers import Env
from orchestrator.core.pipeline import DEFAULT_REVIEWER_TEMPLATE


class CoderReport(Env):
    def test_only_latest_report_for_published_sha(self):
        self.set_scenario({
            'code': [{'write': {'src/a.txt': value}, 'text': 'scartare-' * 10 + value, 'status': 'DONE'}
                     for value in ('prima-prova', 'seconda-prova')],
            'review': [{'verdict': 'CHANGES_REQUIRED'}, {'verdict': 'APPROVED'}]})
        svc = self.service()
        svc.config.data['develop']['report_window_chars'] = 27
        self.run_ticks(svc, 3)
        first = self.tstate(svc, 'T1')['candidate']
        self.run_ticks(svc, 6)
        second = self.tstate(svc, 'T1')['candidate']
        self.assertNotEqual(first, second)
        old, new = self.prompts('review')
        for prompt, sha, marker in ((old, first, 'prima-prova'), (new, second, 'seconda-prova')):
            self.assertIn(f'RAPPORTO DEL CODER (SHA {sha})', prompt)
            self.assertIn('non evidenza verificata', prompt)
            self.assertIn(marker, prompt)
            self.assertNotIn('scartare', prompt)
        self.assertNotIn('prima-prova', new)

    def test_custom_templates_and_stale_binding(self):
        svc = self.service()
        template = self.instance / 'custom.md'
        cfg = {'instructions': {'review': template.name}}
        state = {'candidate': 'abc', 'coder_report': {'sha': 'abc', 'text': 'prova {{base}}'}}
        for body in ('prima {{coder_report}} dopo', 'prima dopo'):
            template.write_text(body, encoding='utf-8')
            prompt = svc.pipeline.review_prompt(svc.task('T1'), state, cfg)
            self.assertEqual(prompt.count('prova {{base}}'), 1)
            self.assertEqual(prompt.index('prova') < prompt.index('dopo'), '{{coder_report}}' in body)
        state['candidate'] = 'def'
        self.assertNotIn('prova', svc.pipeline.review_prompt(svc.task('T1'), state, cfg))

    def test_rc85_pending_review_without_report_keeps_mandate(self):
        self.assertEqual(hashlib.sha256(DEFAULT_REVIEWER_TEMPLATE.encode()).hexdigest(),
                         '4d1a9559f26ea2c73134d166f7d9d53a8cb0306bbe89d72b452bb334a98e92aa')
        svc = self.service()
        self.run_ticks(svc, 2)
        svc.reap()
        state = self.tstate(svc, 'T1')
        state.pop('coder_report', None)
        svc.save_task(state)
        self.run_ticks(svc, 1)
        self.assertEqual(len(self.prompts('code')), 1)
        self.assertNotIn('RAPPORTO DEL CODER', self.prompts('review')[0])

    def test_done_without_changes_replaces_report_on_same_sha(self):
        self.set_scenario({
            'code': [{'write': {'src/a.txt': 'A'}, 'text': 'provvisorio', 'status': 'CANDIDATE'},
                     {'text': 'controllo finale', 'status': 'DONE'}],
            'review': [{'verdict': 'VERIFICATION_PENDING'}, {'verdict': 'APPROVED'}]})
        svc = self.service()
        self.run_ticks(svc, 6)
        first, second = self.prompts('review')
        sha = self.tstate(svc, 'T1')['candidate']
        for prompt in (first, second):
            self.assertIn(f'RAPPORTO DEL CODER (SHA {sha})', prompt)
        self.assertIn('provvisorio', first)
        self.assertIn('controllo finale', second)
        self.assertNotIn('provvisorio', second)
