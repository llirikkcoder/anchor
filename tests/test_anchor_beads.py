"""anchor-beads и его место в anchor-merge: гейты, слот слияния, находки, reap.

Трекер — свой bd в каталоге теста (BEADS_DIR); реальный трекер не трогается.
Данные синтетические.
"""
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'scripts'
sys.path.insert(0, str(SCRIPTS))


def load_script(name):
    loader = importlib.machinery.SourceFileLoader('t_' + name.replace('-', '_'), str(SCRIPTS / name))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = module
    loader.exec_module(module)
    return module


B = load_script('anchor-beads')
M = load_script('anchor-merge')


@unittest.skipUnless(shutil.which('bd'), 'нужен bd')
class BeadsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.repo = Path(cls.tmp.name).resolve() / 'repo'
        cls.repo.mkdir()
        cls.env = {**os.environ, 'BEADS_DIR': str(cls.repo / '.beads'), 'HOME': cls.tmp.name,
                   'GIT_CONFIG_GLOBAL': os.devnull}
        subprocess.run(['git', 'init', '-q'], cwd=cls.repo, check=True, env=cls.env)
        subprocess.run(['git', 'config', 'beads.role', 'maintainer'], cwd=cls.repo, check=True, env=cls.env)
        r = subprocess.run(['bd', 'init', '--prefix', 'tst', '--quiet'], cwd=cls.repo, env=cls.env,
                           capture_output=True, text=True, stdin=subprocess.DEVNULL)
        assert r.returncode == 0, r.stderr
        cls.patch = patch.dict(os.environ, {'BEADS_DIR': cls.env['BEADS_DIR'], 'HOME': cls.tmp.name,
                                            'GIT_CONFIG_GLOBAL': os.devnull})
        cls.patch.start()
        cls.cwd = os.getcwd()
        os.chdir(cls.repo)

    @classmethod
    def tearDownClass(cls):
        os.chdir(cls.cwd)
        cls.patch.stop()
        cls.tmp.cleanup()

    def beads(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = B.main(list(args))
        return rc, buf.getvalue()

    def new(self, title='тема'):
        d, _ = B.bd('create', title, '-t', 'task', want_json=True)
        return B.one(d)['id']

    def ready_ids(self):
        d, _ = B.bd('ready', '--limit', '0', want_json=True)
        return [i['id'] for i in d or []]

    def test_wait_and_answered_per_person(self):
        t = self.new()
        self.assertEqual(self.beads('wait', t, 'kirill', 'порядок слияния')[0], 0)
        self.assertEqual(self.beads('wait', t, 'orch', 'принять итог')[0], 0)
        self.assertNotIn(t, self.ready_ids())
        self.assertEqual(set(B.show(t)['labels']), {'waits:kirill', 'waits:orch'})
        rc, out = self.beads('gates', t)
        self.assertEqual(rc, 1)
        self.assertIn('Ждёт kirill: порядок слияния', out)

        self.beads('answered', t, 'kirill')
        rc, out = self.beads('gates', t)
        self.assertEqual(rc, 1)
        self.assertNotIn('kirill', out)
        self.assertEqual(B.show(t)['labels'], ['waits:orch'])

        self.beads('answered', t)
        self.assertEqual(self.beads('gates', t)[0], 0)
        self.assertFalse(B.show(t).get('labels'))
        self.assertIn(t, self.ready_ids())

    def test_wait_needs_reason(self):
        self.assertEqual(self.beads('wait', self.new(), 'kirill', '  ')[0], 2)

    def test_after_pr_gate_and_merge_stops(self):
        t = self.new()
        self.beads('after-pr', t, '31')
        rc, out = self.beads('gates', t)
        self.assertEqual(rc, 1)
        self.assertIn('gh:pr 31 ', out)  # worker-done ищет гейт этой строкой
        with self.assertRaises(M.Stop) as e:
            M.beads_gate_and_slot(t, {})
        self.assertIn('открытые гейты', str(e.exception))

    def test_found_links_discovered_from(self):
        t = self.new()
        rc, out = self.beads('found', t, 'соседний баг', '-t', 'bug', '-p', '1')
        self.assertEqual(rc, 0)
        fid = out.split()[0]
        f = B.show(fid)
        self.assertEqual((f['issue_type'], f['priority'], f['labels']), ('bug', 1, ['found']))
        deps, _ = B.bd('dep', 'list', fid, want_json=True)
        self.assertEqual([(d['id'], d['dependency_type']) for d in deps], [(t, 'discovered-from')])
        self.assertEqual(self.beads('found', 'tst-nope', 'x')[0], 2)

    def test_slot_and_merge_take_turns(self):
        self.assertEqual(self.beads('slot', 'acquire', 'tst-a')[0], 0)
        self.assertEqual(self.beads('slot', 'acquire', 'tst-b')[0], 3)
        self.assertEqual(self.beads('slot', 'release', 'tst-b')[0], 3)  # чужой не снимаем
        t = self.new()
        with self.assertRaises(M.Stop) as e:
            M.beads_gate_and_slot(t, {})
        self.assertIn('tst-a', str(e.exception))
        self.assertEqual(self.beads('slot', 'release', 'tst-a')[0], 0)
        res = {}
        M.beads_gate_and_slot(t, res)
        self.assertTrue(res['slot'])
        self.assertEqual(B.slot_state()['holder'], t)
        self.beads('slot', 'release', t)
        self.assertTrue(B.slot_state()['available'])

    def test_reap_plan_spares_workers_with_session(self):
        lost = [{'card': 'tst-1', 'status': 'in_progress', 'session': 'abc', 'resume': 'claude --resume abc'},
                {'card': 'tst-2', 'status': 'in_progress', 'session': '', 'ticket': 'AS-2'},
                {'card': 'tst-3', 'status': 'open', 'session': ''}]
        with patch.object(B, 'lost_workers', return_value=lost), patch.object(B, 'bd') as bd:
            rc, out = self.beads('reap')
        self.assertEqual(rc, 0)
        bd.assert_not_called()  # без --apply трекер не трогаем
        self.assertIn('оставить tst-1', out)
        self.assertIn('вернуть в очередь tst-2', out)
        self.assertNotIn('tst-3', out)

    def test_reap_apply_is_scoped_by_id(self):
        lost = [{'card': 'tst-2', 'status': 'in_progress', 'session': ''}]
        calls = []

        def fake_bd(*args, **kw):
            calls.append(args)
            if args[0] == 'show':
                return [{'id': 'tst-2', 'status': 'open'}], None
            return '', subprocess.CompletedProcess(args, 0, '', '')
        with patch.object(B, 'lost_workers', return_value=lost), patch.object(B, 'bd', side_effect=fake_bd):
            self.beads('reap', '--apply')
        reclaim = [c for c in calls if c[0] == 'reclaim']
        self.assertEqual(reclaim, [('reclaim', '--label', 'worker:active', '--id', 'tst-2')])

    def test_record_and_trail(self):
        t = self.new()
        self.assertEqual(self.beads('record', t, 'handoff', 'https://github.com/o/r/pull/9',
                                    '--ref-kind', 'pr', '--source', 'worker-done')[0], 0)
        self.beads('record', t, 'handoff', 'https://github.com/o/r/pull/9', '--ref-kind', 'pr',
                   '--source', 'worker-done')  # повтор ничего не добавляет
        self.beads('wait', t, 'kirill', 'вопрос')
        rc, out = self.beads('trail', t)
        self.assertEqual(rc, 0)
        self.assertEqual(out.count('след handoff · pr https://github.com/o/r/pull/9'), 1)
        self.assertIn('waits:kirill', out)
        self.assertEqual(self.beads('record', t, 'merged', 'x')[0], 2)  # вид из списка bd
        self.assertEqual(self.beads('trail', 'tst-nope')[0], 2)

    def test_journal_written_without_config(self):
        """Журнал пишется переменной (Anchor ставит её сам), config.yaml не тронут."""
        self.assertEqual(os.environ.get('BD_EVENTS_JOURNAL'), '1')
        t = self.new('журналируемая')
        rc, out = self.beads('journal', 'tail', '--issue', t)
        self.assertEqual(rc, 0)
        self.assertIn('create', out)
        self.assertIn('журналируемая', out)
        self.assertFalse(B.journal_on())
        rc, out = self.beads('journal')
        self.assertIn('config.yaml трекера: выключен', out)
        self.assertIn('пишут', out)

    def test_tidy_reads_only(self):
        rc, out = self.beads('tidy')
        self.assertEqual(rc, 0)
        for part in ('В работе без движения', 'Эпики', 'Открытые гейты', 'archived'):
            self.assertIn(part, out)


if __name__ == '__main__':
    unittest.main()
