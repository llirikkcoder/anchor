"""anchor-status --adopt: подхват живых воркеров после перезапуска оркестратора. Данные синтетические."""
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))


def load_script(name):
    loader = importlib.machinery.SourceFileLoader('t_adopt_' + name.replace('-', '_'), str(SCRIPTS / name))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = module
    loader.exec_module(module)
    return module


S = load_script('anchor-status')


def pane(pid, name='', cwd='', status='idle'):
    return {'name': name, 'pane': pid, 'cwd': cwd, 'status': status, 'agent': 'claude', 'session': ''}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.home = patch.object(S, 'HOME', self.base / 'home')
        self.home.start()

    def tearDown(self):
        self.home.stop()
        self.tmp.cleanup()

    def tree(self, name, orch='', marker=None):
        t = self.base / 'wt' / name
        (t / '.anchor').mkdir(parents=True)
        if orch:
            (t / 'CLAUDE.local.md').write_text(
                f'# Ты воркер темы x. Оркестратор — агент herdr «{orch}».\n', encoding='utf-8')
        if marker:
            (t / '.anchor' / 'done.json').write_text(json.dumps(marker), encoding='utf-8')
        return str(t)

    def started(self, anchor, name, tree, orch):
        d = self.base / 'home' / '.anchor' / 'queue' / 'started'
        d.mkdir(parents=True, exist_ok=True)
        (d / f'20261209-000000-{anchor}.json').write_text(json.dumps(
            {'anchor': anchor, 'name': name, 'orchestrator': orch,
             'trees': [{'path': tree, 'branch': 'b', 'repo': '/r'}]}), encoding='utf-8')


class AdoptTest(Base):
    def test_done_while_away_is_accepted_not_waited(self):
        t = self.tree('TST-1', orch='orch-a', marker={
            'status': 'done', 'at': '2026-12-09T01:00:00Z', 'summary': 'починил вход',
            'prs': ['https://example.test/pr/1']})
        panes = [pane('w1:p1', 'orch-a'), pane('w5:p1', 'w-tst-1', t, 'idle')]
        rep = S.adopt_report(S.adopt_candidates(panes, {}), panes, 'orch-a', 'w1:p1')
        self.assertEqual(len(rep['mine']), 1)
        r = rep['mine'][0]
        self.assertEqual(r['action'], 'принять')
        self.assertEqual(r['done']['summary'], 'починил вход')
        self.assertNotIn('wait', r)

    def test_done_and_merged_is_cleanup_not_accept(self):
        """Маркер давно, ветка в origin/main, дерево чистое — принимать нечего, только убрать."""
        t = self.tree('TST-8', orch='orch-a', marker={'status': 'done', 'at': '2026-12-07T00:00:00Z',
                                                      'summary': 'старое'})
        panes = [pane('w1:p1', 'orch-a'), pane('w5:p1', 'w-tst-8', t, 'idle')]
        def act(state, origin_main='abc123'):
            with patch.object(S, 'tree_state', return_value=state), \
                 patch.object(S, 'run', return_value=origin_main):
                cands = S.adopt_candidates(panes, {})
            return S.adopt_report(cands, panes, 'orch-a', 'w1:p1')['mine'][0]['action']

        self.assertEqual(act({'branch': 'b', 'unmerged': 0, 'dirty': 0}), 'убрать')
        self.assertEqual(act({'branch': 'b', 'unmerged': 2, 'dirty': 0}), 'принять')
        self.assertEqual(act({'branch': 'b', 'unmerged': 0, 'dirty': 1}), 'принять')
        # git не ответил или нет origin/main: нули не значат «слито»
        self.assertEqual(act({'branch': '—', 'unmerged': 0, 'dirty': 0}), 'принять')
        self.assertEqual(act({'branch': 'b', 'unmerged': 0, 'dirty': 0}, origin_main=''), 'принять')

    def test_working_with_old_marker_gets_wait(self):
        t = self.tree('TST-2', orch='orch-a', marker={'status': 'done', 'at': '2026-12-01T00:00:00Z'})
        panes = [pane('w1:p1', 'orch-a'), pane('w5:p1', 'w-tst-2', t, 'working')]
        r = S.adopt_report(S.adopt_candidates(panes, {}), panes, 'orch-a', 'w1:p1')['mine'][0]
        self.assertEqual(r['action'], 'ждать')
        self.assertEqual(r['old_marker_at'], '2026-12-01T00:00:00Z')
        self.assertTrue(r['wait'].startswith('worker-done --wait '))
        self.assertIn(t, r['wait'])

    def test_orphans_of_dead_orchestrator_and_rename(self):
        """Новая панель без имени: воркеры ждут «orch-a», которого нет — подсказать вернуть имя."""
        t = self.tree('TST-3', orch='orch-a')
        panes = [pane('w9:p1', ''), pane('w5:p1', 'w-tst-3', t, 'working')]
        rep = S.adopt_report(S.adopt_candidates(panes, {}), panes, '', 'w9:p1')
        self.assertEqual(rep['mine'], [])
        self.assertEqual([r['name'] for r in rep['orphans']['orch-a']], ['w-tst-3'])
        self.assertEqual(rep['rename'], 'herdr agent rename w9:p1 orch-a')

    def test_other_live_orchestrator_workers_ignored(self):
        t = self.tree('TST-4', orch='orch-b')
        panes = [pane('w1:p1', 'orch-a'), pane('w2:p1', 'orch-b'), pane('w5:p1', 'w-tst-4', t)]
        rep = S.adopt_report(S.adopt_candidates(panes, {}), panes, 'orch-a', 'w1:p1')
        self.assertEqual((rep['mine'], rep['orphans'], rep['others']), ([], {}, 1))

    def test_pane_id_parent_has_no_rename_but_mail_hint(self):
        t = self.tree('TST-5', orch='w2:p7')
        panes = [pane('w9:p1', ''), pane('w5:p1', 'w-tst-5', t)]
        rep = S.adopt_report(S.adopt_candidates(panes, {}), panes, '', 'w9:p1')
        self.assertEqual(rep['rename'], '')
        with patch('sys.stdout', new_callable=io.StringIO) as out:
            S.print_adopt(rep, 0)
        self.assertIn('anchor-mail send', out.getvalue())

    def test_queue_record_finds_unprefixed_worker_and_parent(self):
        t = self.tree('TST-6')                    # без CLAUDE.local.md: родитель — из записи очереди
        self.started('tst-ab6', 'agent-six', t, 'orch-a')
        panes = [pane('w1:p1', 'orch-a'), pane('w6:p1', '', t, 'idle')]
        cands = S.adopt_candidates(panes, S.started_records())
        rep = S.adopt_report(cands, panes, 'orch-a', 'w1:p1')
        self.assertEqual([(r['anchor'], r['pane']) for r in rep['mine']], [('tst-ab6', 'w6:p1')])

    def test_dead_worker_pane_is_not_adopted(self):
        t = self.tree('TST-7', orch='orch-a')
        self.started('tst-ab7', 'w-tst-7', t, 'orch-a')
        panes = [pane('w1:p1', 'orch-a')]
        rep = S.adopt_report(S.adopt_candidates(panes, S.started_records()), panes, 'orch-a', 'w1:p1')
        self.assertEqual((rep['mine'], rep['orphans']), ([], {}))

    def test_queue_pending_counts_only_mine_and_orphaned(self):
        d = self.base / 'home' / '.anchor' / 'queue' / 'pending'
        d.mkdir(parents=True)
        for i, orch in enumerate(('orch-a', 'orch-b', 'orch-dead')):
            (d / f'{i}.json').write_text(json.dumps({'orchestrator': orch}), encoding='utf-8')
        self.assertEqual(S.queue_pending({'orch-a'}, {'orch-a', 'orch-b'}), 2)

    def test_brief_is_silent_when_nothing(self):
        with patch('sys.stdout', new_callable=io.StringIO) as out:
            S.print_adopt({'me': 'x', 'mine': [], 'orphans': {}, 'others': 3, 'rename': ''}, 0, brief=True)
        self.assertEqual(out.getvalue(), '')


class SessionStartStdinTest(unittest.TestCase):
    """Хук старта читает source со stdin, но не виснет, если stdin открыт и пуст (09.12.2026)."""

    def test_open_empty_stdin_does_not_hang(self):
        import subprocess
        hook = Path(__file__).resolve().parents[1] / 'hooks' / 'anchor-session-start.sh'
        with tempfile.TemporaryDirectory() as d:
            subprocess.run(['git', 'init', '-q', d], check=True)
            env = dict(os.environ, ANCHOR_LINK_BIN='0', PATH='/usr/bin:/bin')   # без herdr и bd
            p = subprocess.Popen(['sh', str(hook)], cwd=d, env=env, stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                p.wait(timeout=15)              # stdin не закрываем — как у чужого вызывающего
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
                self.fail('хук старта повис на чтении stdin')
            finally:
                for f in (p.stdin, p.stdout, p.stderr):
                    f.close()
            self.assertEqual(p.returncode, 0)


if __name__ == '__main__':
    unittest.main()
