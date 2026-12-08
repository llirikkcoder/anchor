"""anchor-status --workers: карточки bd worker:active против панелей herdr. Данные синтетические."""
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))


def load_script(name):
    loader = importlib.machinery.SourceFileLoader('t_' + name.replace('-', '_'), str(SCRIPTS / name))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = module
    loader.exec_module(module)
    return module


S = load_script('anchor-status')


def card(cid, assignee, title, labels=('worker:active',), notes=''):
    return {'id': cid, 'assignee': assignee, 'title': title, 'status': 'in_progress',
            'labels': list(labels), 'notes': notes}


def pane(pid, name='', cwd='', status='idle', agent='claude', session=''):
    return {'name': name, 'pane': pid, 'cwd': cwd, 'status': status, 'agent': agent,
            'session': session}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        p = patch.object(S, 'HOME', self.home)
        p.start()
        self.addCleanup(p.stop)

    def session_file(self, tree, sid, mtime=1_700_000_000):
        d = self.home / '.claude' / 'projects' / tree
        d.mkdir(parents=True, exist_ok=True)
        f = d / f'{sid}.jsonl'
        f.write_text('{}\n')
        os.utime(f, (mtime, mtime))
        return f

    def row(self, rep, worker):
        return next(r for r in rep['rows'] if r['worker'] == worker)


class Matching(Base):
    def test_name_wins_over_stale_pane_in_notes(self):
        """В заметке старая панель, воркер переехал: сопоставляем по имени."""
        tree = '/x/wt/TST-1-a'
        rep = S.workers_report(
            [card('c-1', 'tst1', 'TST-1: одно', notes=f'pane=w10:p1 tree={tree} model=sonnet')],
            [pane('w10:p1', 'other', '/x/wt/other'), pane('w20:p1', 'tst1', tree, 'working', session='s-live')],
            {})
        r = self.row(rep, 'tst1')
        self.assertEqual((r['pane'], r['alive'], r['session'], r['status']),
                         ('w20:p1', 'да', 's-live', 'working'))
        self.assertEqual(rep['lost'], [])
        self.assertEqual([p['pane'] for p in rep['extra']], ['w10:p1'])

    def test_alive_outside_tree(self):
        rep = S.workers_report(
            [card('c-2', 'tst2', 'TST-2: два', notes='pane=w11:p1 tree=/x/wt/TST-2-b')],
            [pane('w11:p3', 'tst2', '/home/u', 'done', session='s-2')], {})
        r = self.row(rep, 'tst2')
        self.assertEqual((r['alive'], r['pane'], r['session']), ('вне дерева', 'w11:p3', 's-2'))

    def test_unnamed_pane_matched_by_tree_then_by_ticket_code(self):
        rep = S.workers_report(
            [card('c-3', 'w3', 'TST-3: три', notes='tree=/x/wt/TST-3-c'),
             card('c-4', 'w4', 'TST-4: четыре')],
            [pane('w30:p1', '', '/x/wt/TST-3-c'), pane('w40:p1', '', '/x/wt/TST-4-renamed')], {})
        self.assertEqual(self.row(rep, 'w3')['pane'], 'w30:p1')
        self.assertEqual(self.row(rep, 'w4')['pane'], 'w40:p1')
        self.assertEqual(self.row(rep, 'w4')['alive'], 'да')

    def test_own_pane_is_never_a_worker(self):
        rep = S.workers_report([], [pane('w1:p1', 'orch', '/x/repo')], {}, me_pane='w1:p1')
        self.assertEqual(rep['extra'], [])

    def test_ball_from_waits_labels(self):
        rep = S.workers_report(
            [card('c-5', 'w5', 'TST-5: мяч', labels=('worker:active', 'waits:human', 'area:x')),
             card('c-6', 'w6', 'TST-6: без мяча')], [], {})
        self.assertEqual(self.row(rep, 'w5')['ball'], 'human')
        self.assertEqual(self.row(rep, 'w6')['ball'], '')


class Lost(Base):
    def test_lost_card_gets_newest_session_and_resume(self):
        tree = '/x/_wt/TST-7.d'
        enc = '-x--wt-TST-7-d'
        self.session_file(enc, 'old-sess', 1_700_000_000)
        self.session_file(enc, 'new-sess', 1_700_000_500)
        rep = S.workers_report(
            [card('c-7', 'w7', 'TST-7: потерян', notes=f'pane=w70:p1 tree={tree}')], [], {})
        r = rep['lost'][0]
        self.assertEqual((r['alive'], r['pane'], r['was_pane']), ('нет', '', 'w70:p1'))
        self.assertEqual((r['session'], r['session_how']), ('new-sess', 'по дереву'))
        self.assertEqual(r['resume'], f'cd {tree} && claude --resume new-sess')
        self.assertFalse(r['tree_exists'])

    def test_tree_from_queue_record_and_ticket_fallback(self):
        """tree= в карточке нет: дерево из записи очереди; сессия переехавшего дерева — по коду."""
        self.session_file('-x-old-worktrees-tst-8-e', 'moved-sess')
        self.session_file('-private-tmp-claude-x-tst-8-scratch', 'scratch-sess', 1_800_000_000)
        rep = S.workers_report(
            [card('c-8', 'w8', 'TST-8: очередь')], [],
            {'c-8': {'name': 'w-tst8', 'tree': '/x/wt/TST-8-e'}})
        r = rep['lost'][0]
        self.assertEqual(r['tree'], '/x/wt/TST-8-e')
        self.assertEqual((r['session'], r['session_how']), ('moved-sess', 'по коду тикета'))

    def test_queue_record_name_matches_live_pane(self):
        rep = S.workers_report(
            [card('c-9', 'w9', 'TST-9: имя из очереди')],
            [pane('w90:p1', 'w-tst9-long', '/x/elsewhere')],
            {'c-9': {'name': 'w-tst9-long', 'tree': ''}})
        self.assertEqual(self.row(rep, 'w9')['pane'], 'w90:p1')

    def test_codex_worker_resume(self):
        rep = S.workers_report(
            [card('c-10', 'rev', 'Ревьюер', notes='pane=w5:p3 tree=/x/wt/rev model=codex')], [], {})
        r = rep['lost'][0]
        self.assertEqual((r['kind'], r['resume']), ('codex', 'cd /x/wt/rev && codex resume --last'))

    def test_no_session_no_resume(self):
        rep = S.workers_report([card('c-11', 'w11', 'TST-11: пусто', notes='tree=/x/wt/none')], [], {})
        self.assertEqual((rep['lost'][0]['session'], rep['lost'][0]['resume']), ('', ''))


class Restore(Base):
    """Как вернуть дерево потерянной карточки: git подменён."""

    def lost_row(self, tree, started=None):
        rep = S.workers_report([card('c-r', 'wr', 'TST-20: потерян', notes=f'tree={tree}')], [],
                               started or {})
        return rep['lost'][0]

    def fake_git(self, refs):
        def run(cmd, cwd=None, timeout=20):
            return 'sha' if cmd[-1] in refs else ''
        return patch.object(S, 'run', side_effect=run)

    def test_branch_from_queue_record_local(self):
        row = self.lost_row('/x/wt/TST-20-a', {'c-r': {'name': 'wr', 'tree': '', 'branch': 'TST-20-real',
                                                       'repo': '/x/repo'}})
        with self.fake_git({'refs/heads/TST-20-real'}):
            plan = S.restore_plan(row, '/x/cwd')
        self.assertEqual(plan['branch_at'], 'локально')
        self.assertEqual(plan['add'], 'git -C /x/repo worktree add /x/wt/TST-20-a TST-20-real')

    def test_branch_only_in_origin_from_tree_name(self):
        row = self.lost_row('/x/wt/TST-21-b')
        with self.fake_git({'refs/remotes/origin/TST-21-b'}):
            plan = S.restore_plan(row, '/x/cwd')
        self.assertEqual(plan['branch_at'], 'в origin')
        self.assertEqual(plan['add'], 'git -C /x/cwd worktree add /x/wt/TST-21-b TST-21-b')

    def test_no_branch_anywhere(self):
        row = self.lost_row('/x/wt/TST-22-c')
        with self.fake_git(set()):
            plan = S.restore_plan(row, '/x/cwd')
        self.assertEqual(plan, {'branch': 'TST-22-c', 'branch_at': ''})

    def test_existing_tree_reports_what_to_save(self):
        tree = self.home / 'wt' / 'TST-23-d'
        tree.mkdir(parents=True)
        row = self.lost_row(str(tree))
        self.assertTrue(row['tree_exists'])
        self.assertEqual(row['status'], 'in_progress')
        with patch.object(S, 'tree_state', return_value={'branch': 'TST-23-d', 'unmerged': 2, 'dirty': 1}):
            plan = S.restore_plan(row, '/x/cwd')
        self.assertEqual(plan, {'unmerged': 2, 'dirty': 1, 'branch': 'TST-23-d'})

    def test_ticket_code_matches_whole_word_only(self):
        rep = S.workers_report([card('c-x', 'wx', 'TST-25: короткий код')],
                               [pane('w9:p1', '', '/x/wt/TST-250-other')], {})
        self.assertEqual(rep['lost'][0]['worker'], 'wx')
        self.assertTrue(S.has_code('TST-25', '-x-wt-tst-25-a'))
        self.assertFalse(S.has_code('TST-25', 'TST-250-other'))


class Cli(Base):
    """Сквозной прогон с заглушками bd и herdr на PATH."""

    def test_cli_table_and_json(self):
        bin_dir = self.home / 'bin'
        bin_dir.mkdir()
        cards = [card('c-1', 'alive1', 'TST-1: жив', labels=('worker:active', 'waits:orch'),
                      notes='tree=/x/wt/TST-1'),
                 card('c-2', 'gone2', 'TST-2: пропал', notes='pane=w9:p9 tree=/x/wt/TST-2')]
        agents = {'result': {'agents': [
            {'pane_id': 'w1:p1', 'name': 'alive1', 'cwd': '/x/wt/TST-1', 'agent_status': 'working',
             'agent': 'claude', 'agent_session': {'value': 'sess-1'}}]}}
        (bin_dir / 'bd').write_text('#!/bin/sh\ncat <<\'EOF\'\n' + json.dumps(cards) + '\nEOF\n')
        (bin_dir / 'herdr').write_text('#!/bin/sh\ncat <<\'EOF\'\n' + json.dumps(agents) + '\nEOF\n')
        for f in bin_dir.iterdir():
            f.chmod(0o755)
        self.session_file('-x-wt-TST-2', 'sess-2')
        env = dict(os.environ, PATH=f'{bin_dir}:{os.environ["PATH"]}', HOME=str(self.home),
                   HERDR_PANE_ID='w0:p0')
        env.pop('BEADS_DIR', None)
        run = lambda *a: subprocess.run([sys.executable, str(SCRIPTS / 'anchor-status'), '--workers', *a],
                                        cwd=self.home, env=env, capture_output=True, text=True, timeout=30)
        out = run()
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('alive1', out.stdout)
        self.assertIn('БЕЗ ЖИВОЙ ПАНЕЛИ', out.stdout)
        self.assertIn('claude --resume sess-2', out.stdout)
        data = json.loads(run('--json').stdout)
        self.assertEqual([r['worker'] for r in data['lost']], ['gone2'])

    def test_cli_without_bd_says_so(self):
        env = dict(os.environ, PATH='/usr/bin:/bin', HOME=str(self.home))
        out = subprocess.run([sys.executable, str(SCRIPTS / 'anchor-status'), '--workers'],
                             cwd=self.home, env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 1)
        self.assertIn('bd не ответил', out.stdout)


if __name__ == '__main__':
    unittest.main()
