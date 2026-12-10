"""Protocol errors are task-local; no repeated coding or invented review gate."""
import json
from unittest import TestCase
from helpers import Env, write_json
from orchestrator.adapters.protocol import normalize_code, normalize_review, ProtocolError


class ProtocolTests(TestCase):
    def test_markdown_and_punctuation(self):
        for text in ['**STATUS:** DONE. Tutti i test sono verdi.', '- **STATUS**: `DONE` — ok',
                     '> STATUS: DONE!', 'STATUS: DONE; summary', '```text\nSTATUS: DONE\n```',
                     'STATUS: DONE\n**STATUS:** DONE.']:
            with self.subTest(text=text):
                self.assertEqual(normalize_code(text)['status'], 'DONE')

    def test_missing_unknown_conflicting(self):
        for text in ['No status', 'STATUS: DONEISH', 'STATUS: DONE?', 'STATUS: DONE or STOP',
                     'STATUS: DONE\nSTATUS: STOP', 'STATUS: DONE; STATUS: CANDIDATE',
                     '```python\nSTATUS: DONE\n```', 'STATUS: STOP', '{"status":"DONE","status":"STOP"}']:
            with self.subTest(text=text), self.assertRaises(ProtocolError):
                normalize_code(text)

    def test_structured_contract(self):
        obj = dict(status='DONE', report='ok', question='', category='technical', options=[], recommendation='')
        self.assertEqual(normalize_code(json.dumps(obj)), obj)
        for bad in [{**obj, 'status': 'UNRESOLVED'}, {**obj, 'options': 'bad'}, {**obj, 'extra': 1}]:
            with self.assertRaises(ProtocolError):
                normalize_code('', bad, explicit=True)
        with self.assertRaises(ProtocolError):
            normalize_code('STATUS: STOP', obj, explicit=True)
        with self.assertRaises(ProtocolError):
            normalize_review('{"sha":1,"verdict":"APPROVED","report":"ok"}')


class RecoveryTests(Env):
    def test_recover_without_repeating_coder_and_restart(self):
        self.set_scenario({'code': [{'write': {'src/a.txt': 'partial'}, 'text': 'Implementation completed; tests passed.'}],
                           'recover_code': [{'status': 'DONE', 'text': 'Implementation completed; tests passed.', 'write': {'scratch.txt': 'isolated'}}],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.run_ticks(svc, 1)
        t = svc.store.task('T1')
        self.assertEqual(t['counters']['protocol_errors'], 1)
        self.assertTrue(t['protocol_recovery'])
        svc.release()
        svc = self.service(approve=False)
        self.run_ticks(svc, 14)
        self.assertEqual(svc.store.task('T1')['status'], 'DONE')
        self.assertEqual(len(self.prompts('code')), 1)
        self.assertEqual(len(self.prompts('recover_code')), 1)
        self.assertNotIn('Mandato T1', self.prompts('recover_code')[0])
        self.assertFalse((svc.pipeline.repo_dir('T1')/'scratch.txt').exists())
        self.assertEqual((svc.pipeline.repo_dir('T1')/'src/a.txt').read_text(), 'partial')

    def test_limit_blocks_only_task(self):
        p = self.project(); p['develop'] = {'protocol_error_limit': 2}
        write_json(self.instance/'project.json', p)
        plan = self.plan(); plan['tasks'].append(self.task('T2', ['other/*']))
        write_json(self.instance/'plan.json', plan)
        self.set_scenario({'code': [{'write': {'src/a.txt': 'partial'}, 'text': 'No status'},
                                    {'write': {'other/b.txt': 'B'}, 'status': 'DONE'}],
                           'recover_code': [{'text': 'STATUS: DONE\nSTATUS: STOP'}],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service(); self.run_ticks(svc, 20)
        t = svc.store.task('T1')
        self.assertEqual(t['status'], 'BLOCKED_TECHNICAL')
        self.assertEqual(t['counters']['protocol_errors'], 2)
        self.assertEqual(t['counters']['agent_errors'], 0)
        self.assertEqual(svc.store.task('T2')['status'], 'DONE')
        self.assertFalse(svc.svc.get('safe_mode'))
        self.assertFalse(svc.stopping)
        self.assertEqual(len(self.prompts('recover_code')), 1)
        self.assertFalse(self.control(svc, 'stop', who='guest')['ok'])
        self.assertFalse(svc.stopping)
        self.assertTrue(self.control(svc, 'stop')['ok'])
        self.assertTrue(svc.stopping)

    def test_review_recovery_cannot_invent_evidence(self):
        self.set_scenario({'code': [{'write': {'src/a.txt':'A'}, 'status':'DONE'}],
                           'review':[{'raw':'{"sha":"__SHA__","verdict":"CHANGES_REQUIRED","report":"finding","extra":true}'}],
                           'recover_review':[{'verdict':'APPROVED','report':'fabricated'}]})
        svc = self.service(); self.run_ticks(svc, 14)
        t = svc.store.task('T1')
        self.assertEqual(t['status'], 'BLOCKED_TECHNICAL')
        self.assertEqual(t['counters']['protocol_errors'], 3)
        self.assertEqual(len(self.prompts('code')), 1)
        self.assertEqual(len(self.prompts('review')), 1)
        self.assertEqual(len(self.prompts('recover_review')), 2)
        self.assertNotEqual(t.get('verdict'), 'APPROVED')

    def test_external_interrupt_is_not_operator_stop(self):
        from unittest.mock import patch
        svc = self.service()
        with patch.object(svc, 'tick', side_effect=KeyboardInterrupt):
            self.assertEqual(svc.run_forever(), 1)
        self.assertFalse(svc.svc.get('stopped_by_operator'))
        self.assertFalse(svc.svc.get('stop_requested'))


class ProviderTests(TestCase):
    def test_claude_envelope_and_structured_preference(self):
        from types import SimpleNamespace
        from orchestrator.adapters.claude_code import ClaudeCodeAdapter
        from orchestrator.adapters.base import AgentResult, OK
        adapter = ClaudeCodeAdapter('a', {'command': ['claude', '-p', '--output-format', 'json']}, {})
        obj = dict(status='DONE', report='done', question='', category='technical', options=[], recommendation='')
        envelope = dict(type='result', is_error=False, result='', structured_output=obj)
        def finish(data, rc=0):
            return adapter.finish('code', SimpleNamespace(returncode=rc, stdout=json.dumps(data), stderr=''),
                                  {'schema_requested':True}, AgentResult(kind=OK), 0)
        self.assertEqual(finish(envelope).structured, obj)
        self.assertEqual(finish({**envelope, 'structured_output': {'status':'DONE'}}).kind, 'invalid_output')
        self.assertEqual(finish({**envelope, 'result':'STATUS: STOP'}).kind, 'invalid_output')
        self.assertEqual(finish({'type':'result', 'subtype':'error_max_structured_output_retries', 'is_error':True}, 1).kind, 'invalid_output')
        self.assertEqual(finish({'type':'other'}).kind, 'invalid_output')

    def test_codex_prepares_schema_and_final_file(self):
        from orchestrator.adapters.codex import CodexAdapter
        adapter = CodexAdapter('a', {'command':['codex','exec','-']}, {})
        args = adapter.prepare_command('code', {'schema_file':'schema.json','output_file':'out.txt'})
        self.assertIn('--output-schema', args)
        self.assertIn('--output-last-message', args)
        self.assertEqual(args[-1], '-')

    def test_reformatter_cannot_resolve_contradictory_or_empty_evidence(self):
        from orchestrator.adapters.protocol import check_recovered_code
        for text in ('', 'STATUS: DONE\nSTATUS: STOP'):
            with self.subTest(text=text), self.assertRaises(ProtocolError):
                check_recovered_code({'text':text}, {'status':'DONE','report':'ok'})
