"""V37 (V4RC1.5 X05 e finestre residue): operazioni lunghe e destinazioni occupate all'ultimo istante.

X05: mentre il motore aggiorna molti file, il comando di arresto si esegue subito (non a fine giro),
l'heartbeat avanza e la pulizia delle copie del motore si ferma dopo un tempo fissato e prosegue al giro
successivo. L'aggiornamento iniziato si completa sempre: nessun file resta a metà.

Destinazioni: anche il percorso interno verso cui il motore sposta il file dell'utente può comparire fra il
controllo e la rinomina; non si sostituisce mai.

Orologio simulato: ogni file "dura" un tempo fissato, nessuna misura di tempo reale. Git reale in cartelle
temporanee, agenti simulati.
"""
import os
import unittest
from unittest.mock import patch

import test_v24_folder as v24
from orchestrator.core import controlauth
from orchestrator.core import storage as storage_mod
from orchestrator.core.util import read_json, write_json

NAMES = [f'src/f{i}.txt' for i in range(8)]
FOREIGN = b'from another program'
same = v24.same


class LongUpdateLocal(v24.FolderEnv):
    def ready_to_update(self):
        for rel in NAMES:
            self.write(rel, '0\n')
        self.set_scenario({'code': [{'write': {rel: '1\n' for rel in NAMES}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.until_done(svc)
        return svc

    def send(self, cmd, **args):
        """Come la CLI: il comando firmato resta in attesa, lo legge il servizio."""
        name = f'000-{cmd}'
        inbox = self.instance / 'control' / 'inbox'
        inbox.mkdir(parents=True, exist_ok=True)
        write_json(inbox / f'{name}.json',
                   controlauth.sign(self.instance, dict(id=name, cmd=cmd, by='op', args=args)))
        return self.instance / 'control' / 'processed' / f'{name}.json'

    def assert_updated(self):
        self.assertEqual({self.read(rel) for rel in NAMES}, {'1\n'})

    def slow_place(self, on_file):
        real = storage_mod.Storage._place

        def place(storage, rel, *a, **kw):
            on_file(rel)
            out = real(storage, rel, *a, **kw)
            self.clock.advance(5)
            return out
        return patch.object(storage_mod.Storage, '_place', place)

    def test_stop_and_heartbeat_do_not_wait_for_the_end_of_the_update(self):
        svc = self.ready_to_update()
        seen, beats, processed = [], [], []

        def on_file(rel):
            if not processed:
                processed.append(self.send('stop', now=True))
            seen.append(processed[0].exists())
            beats.append(read_json(self.instance / 'state' / 'heartbeat.json')['epoch'])
        with self.slow_place(on_file):
            svc.tick()
        self.assertGreaterEqual(len(seen), len(NAMES))
        self.assertFalse(seen[0])
        self.assertTrue(all(seen[1:]))  # eseguito fra il primo e il secondo file
        self.assertEqual(sorted(set(beats[1:])), beats[1:])  # un battito nuovo a ogni file
        self.assertTrue(read_json(processed[0])['result']['ok'])
        self.assertTrue(svc.stopping)
        self.assert_updated()  # l'aggiornamento iniziato si completa
        self.assertEqual(self.events('storage_error'), [])

    def test_cleanup_left_by_a_stop_is_completed_after_the_restart(self):
        svc = self.ready_to_update()
        with self.slow_place(lambda rel: self.send('stop', now=True) if rel == NAMES[0] else None):
            svc.tick()
        self.assertTrue(svc.stopping)
        svc.shutdown()
        svc = self.restart(svc)
        svc.tick()
        svc.tick()
        self.assert_updated()
        self.assertEqual(self.staging_dirs(), [])
        self.assertEqual(self.storage_questions(svc), [])
        self.assertEqual(self.kept(storage_mod.RECOVERED_DIR), {})
        if self.mode == 'gdrive':  # il backup rimandato si fa al riavvio
            self.assertEqual(self.state()['backup']['head'], self.origin_git('rev-parse', 'main').strip())

    def test_other_commands_wait_and_are_not_lost(self):
        svc = self.ready_to_update()
        sent = []

        def on_file(rel):
            if not sent:
                sent.append(self.send('pause'))
            self.assertFalse(sent[0].exists())
        with self.slow_place(on_file):
            svc.tick()
        self.assert_updated()
        svc.tick()
        self.assertTrue(read_json(sent[0])['result']['ok'])
        self.assertTrue(svc.svc['paused'])

    def test_reading_a_stop_does_not_release_held_tasks(self):
        """Un task trattenuto per una modifica del piano resta trattenuto fino al giro successivo."""
        svc = self.service()
        (self.instance / 'control' / 'inbox').mkdir(parents=True, exist_ok=True)
        svc._held = {'T1'}
        svc.process_control(only_stop=True)
        self.assertEqual(svc._held, {'T1'})

    def test_cleanup_is_split_between_checks_of_the_commands(self):
        svc = self.ready_to_update()
        real_cleanup, real_pulse = storage_mod.Storage._cleanup_stage, storage_mod.Storage._pulse
        added = []

        def cleanup(storage, st, name):
            if not added:  # copie preparate rimaste: la pulizia ha molti file da togliere
                added.append(name)
                for rel in NAMES:
                    p = self.pdir / name / 'new' / rel
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_bytes(b'1\n')
            return real_cleanup(storage, st, name)

        def pulse(storage):
            self.clock.advance(1)  # ogni file dura un secondo
            real_pulse(storage)
        left = []
        with patch.object(storage_mod.Storage, '_cleanup_stage', cleanup), \
                patch.object(storage_mod.Storage, '_pulse', pulse):
            svc.tick()
            self.assert_updated()
            left.append(self.staged_files())
            self.assertGreater(left[0], 0)  # non tutto in un giro
            while left[-1]:
                svc.tick()
                left.append(self.staged_files())
                self.assertLess(left[-1], left[-2])  # ogni giro avanza
        svc.tick()
        self.assertEqual(self.staging_dirs(), [])
        self.assertEqual(self.kept(storage_mod.RECOVERED_DIR), {})
        self.assertEqual(self.storage_questions(svc), [])

    def staged_files(self):
        return sum(p.is_file() for d in self.staging_dirs() for p in (self.pdir / d).rglob('*'))


class LongUpdateDrive(v24.DriveEnv, LongUpdateLocal):
    pass


@unittest.skipIf(os.name == 'nt', 'Windows: os.rename itself refuses an existing name')
class OccupiedTargetLocal(v24.FolderEnv):
    """Un file compare nella destinazione interna subito prima della rinomina del file dell'utente."""

    def occupy(self):
        """Alla rinomina di `src/keep.txt` crea prima un file estraneo nella destinazione."""
        real = os.rename
        dest = self.pdir / 'src' / 'keep.txt'
        fired = []

        def rename(src, dst, *a, **kw):
            if same(src, dest) and not fired:
                target = os.path.join(os.path.dirname(dst), 'keep.txt')
                fired.append(target)
                with open(target, 'xb') as f:
                    f.write(FOREIGN)
            return real(src, dst, *a, **kw)
        return patch.object(storage_mod.os, 'rename', rename), fired

    def test_update_keeps_both_files(self):
        self.change_keep()
        svc = self.service()
        self.until_done(svc)
        patcher, fired = self.occupy()
        with patcher:
            svc.tick()
        self.assertTrue(fired)
        self.assertEqual(len(self.files_with(FOREIGN)), 1)
        self.assertEqual(self.read('src/keep.txt'), 'keep\n')  # il file dell'utente è tornato al suo posto
        svc.tick()
        self.assertEqual(len(self.files_with(FOREIGN)), 1)
        self.assertEqual(self.read('src/keep.txt'), 'new keep\n')
        self.assertEqual(self.storage_questions(svc), [])

    def test_discard_keeps_both_files_and_completes(self):
        svc = self.service()
        self.write('src/keep.txt', 'by hand\n')
        svc.tick()
        [q] = self.storage_questions(svc)
        self.answer(svc, q['id'], '2')
        patcher, fired = self.occupy()
        with patcher:
            svc.tick()
        self.assertTrue(fired)
        self.assertEqual(self.read('src/keep.txt'), 'by hand\n')
        svc.tick()
        self.assertEqual(self.read('src/keep.txt'), 'keep\n')
        self.assertEqual(len(self.files_with(FOREIGN)), 1)
        self.assertEqual(len(self.files_with(b'by hand\n')), 1)


class OccupiedTargetDrive(v24.DriveEnv, OccupiedTargetLocal):
    pass


class WriteAtPublicationLocal(v24.FolderEnv):
    """V4RC13-X05: scrittura fra l'ultima verifica della copia e la pubblicazione. Non passa inosservata,
    anche se il controllo periodico della cartella è lontano."""

    def storage_cfg(self):
        return dict(super().storage_cfg(), scan_seconds=3600)

    def test_change_during_the_publication_is_asked_at_the_next_check(self):
        self.change_keep()
        svc = self.service()
        self.until_done(svc)
        real = storage_mod._replace
        dest = self.pdir / 'src' / 'keep.txt'

        def replace(src, dst):
            if same(dst, dest):
                with open(src, 'wb') as f:
                    f.write(v24.LATEST)
            return real(src, dst)
        with patch.object(storage_mod, '_replace', replace):
            svc.tick()
        svc.tick()
        [q] = self.storage_questions(svc)
        self.assertIn('src/keep.txt', q['problem'])
        self.assertEqual(self.origin_show('src/keep.txt'), 'new keep\n')
        self.assertEqual(len(self.files_with(v24.LATEST)), 1)


class WriteAtPublicationDrive(v24.DriveEnv, WriteAtPublicationLocal):
    def storage_cfg(self):
        return dict(v24.DriveEnv.storage_cfg(self), scan_seconds=3600)


if __name__ == '__main__':
    unittest.main()
