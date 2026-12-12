"""Запросы воркеров, подпись панели и выбор пространства; herdr, bd и очередь — заглушки во временном каталоге."""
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
HOOK = Path(__file__).resolve().parents[1] / 'hooks' / 'anchor-session-start.sh'
sys.path.insert(0, str(SCRIPTS))


def load_script(name):
    loader = importlib.machinery.SourceFileLoader('t_' + name.replace('-', '_'), str(SCRIPTS / name))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = module
    loader.exec_module(module)
    return module


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.log = self.root / 'herdr.log'
        self.env = dict(os.environ, PATH=f'{self.bin}:{os.environ["PATH"]}',
                        HOME=str(self.root), ANCHOR_REQUESTS_DIR=str(self.root / 'requests'),
                        ANCHOR_QUEUE_DIR=str(self.root / 'queue'), TEST_DATA=str(self.root),
                        HERDR_PANE_ID='w9:p1', ANCHOR_PARENT='orch')
        self.env.pop('ANCHOR_ORCHESTRATOR', None)
        self.stub('herdr', '''import json, os, pathlib, sys
root = pathlib.Path(os.environ['TEST_DATA'])
a = sys.argv[1:]
with (root / 'herdr.log').open('a') as f: f.write(json.dumps(a) + '\\n')
if a[:2] == ['agent', 'prompt'] and os.environ.get('HERDR_FAIL_PROMPT'): sys.exit('нет такого агента')
if a[:2] == ['agent', 'list']:
    print(json.dumps({'result': {'agents': [{'name': 'w-me', 'pane_id': 'w9:p1', 'cwd': '/x'}]}}))
elif a[:2] == ['pane', 'get']:
    print(json.dumps({'result': {'pane': {'tab_id': 'w9:t1', 'workspace_id': 'w9'}}}))
''')
        self.stub('anchor-queue-stub', '''import os, pathlib, sys
with (pathlib.Path(os.environ['TEST_DATA']) / 'queue.log').open('a') as f: f.write(' '.join(sys.argv[1:]) + '\\n')
if os.environ.get('QUEUE_FAIL'): sys.exit('очередь не приняла')
''')
        self.stub('bd', '''import json, sys
if sys.argv[1] == 'show': print(json.dumps([{'title': 'Длинный заголовок якоря из beads'}]))
''')
        self.env['ANCHOR_QUEUE_BIN'] = str(self.bin / 'anchor-queue-stub')

    def stub(self, name, body):
        p = self.bin / name
        p.write_text(f'#!{sys.executable}\n{body}')
        p.chmod(0o755)

    def run_script(self, name, *args, cwd=None, env=None, ok=True):
        r = subprocess.run([sys.executable, str(SCRIPTS / name), *args], cwd=cwd or self.root,
                           capture_output=True, text=True, env={**self.env, **(env or {})})
        if ok:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def herdr_calls(self):
        return [json.loads(l) for l in self.log.read_text().splitlines()] if self.log.exists() else []

    def request(self, *extra, env=None, ok=True):
        return self.run_script('anchor-request-worker', '--why', 'нужен протокол OQ', '--task', 'поправить OQ',
                               '--anchor', 'as-2856', *extra, env=env, ok=ok)

    def only_request(self):
        files = [f for f in sorted((self.root / 'requests').glob('rq-*.json')) if not f.name.endswith('.topic.json')]
        self.assertEqual(len(files), 1)
        return json.loads(files[0].read_text())


class RequestWorkerTests(Base):
    def test_request_is_file_plus_structured_message(self):
        r = self.request('--urgency', 'high')
        req = self.only_request()
        self.assertEqual((req['status'], req['orchestrator'], req['urgency'], req['kind']),
                         ('open', 'orch', 'high', 'claude'))
        self.assertEqual(req['from']['name'], 'w-me')
        prompts = [c for c in self.herdr_calls() if c[:2] == ['agent', 'prompt']]
        self.assertEqual(prompts[0][2], 'orch')
        self.assertTrue(prompts[0][3].startswith(f"ЗАПРОС ВОРКЕРА {req['id']}\n"))
        self.assertIn(str(self.root / 'requests' / (req['id'] + '.json')), prompts[0][3])
        self.assertIn(req['id'], r.stdout)

    def test_undelivered_request_keeps_file_and_exits_3(self):
        r = self.request(env={'HERDR_FAIL_PROMPT': '1'}, ok=False)
        self.assertEqual(r.returncode, 3)
        self.assertIn('НЕ доставлен', r.stderr)
        self.assertEqual(self.only_request()['status'], 'open')

    def test_orchestrator_from_role_file_and_error_without_one(self):
        tree = self.root / 'tree'
        tree.mkdir()
        (tree / 'CLAUDE.local.md').write_text('# Ты воркер темы x. Оркестратор — агент herdr «w2:p7».\n')
        subprocess.run(['git', 'init', '-q', str(tree)], check=True)
        r0 = self.run_script('anchor-request-worker', '--why', 'w', '--task', 't', env={'ANCHOR_PARENT': ''}, ok=False)
        self.assertNotEqual(r0.returncode, 0)  # нет ни ANCHOR_PARENT, ни роли
        self.assertFalse((self.root / 'requests').exists() and list((self.root / 'requests').glob('rq-*.json')))
        r = self.run_script('anchor-request-worker', '--why', 'w', '--task', 't', cwd=tree, env={'ANCHOR_PARENT': ''})
        self.assertEqual(self.only_request()['orchestrator'], 'w2:p7')
        self.assertIn('w2:p7', r.stdout)


class RequestsCliTests(Base):
    def setUp(self):
        super().setUp()
        self.request()
        self.rid = self.only_request()['id']

    def test_list_shows_open_and_status_summary_lists_it(self):
        out = self.run_script('anchor-requests', 'list').stdout
        self.assertIn(self.rid, out)
        sys.path.insert(0, str(SCRIPTS))
        with patch.dict(os.environ, self.env):
            import anchor_requests
            self.assertEqual([r['id'] for r in anchor_requests.open_requests()], [self.rid])

    def test_accept_new_builds_topic_and_queues_it_once(self):
        self.run_script('anchor-requests', 'accept', self.rid, '--anchor', 'as-3000', '--repo', str(self.root / 'repo'))
        topic = json.loads((self.root / 'requests' / f'{self.rid}.topic.json').read_text())
        self.assertEqual((topic['anchor'], topic['name'], topic['orchestrator']), ('as-3000', 'w-as-3000', 'w-me'))
        self.assertEqual(topic['trees'][0]['branch'], 'feat/as-3000')
        self.assertIn('поправить OQ', Path(topic['prompt_file']).read_text())
        self.assertEqual((self.root / 'queue.log').read_text().count('add '), 1)
        req = self.only_request()
        self.assertEqual((req['status'], req['closed']['by']), ('accepted', 'w-me'))
        again = self.run_script('anchor-requests', 'accept', self.rid, '--anchor', 'as-3001', ok=False)
        self.assertNotEqual(again.returncode, 0)
        self.assertIn('уже accepted', again.stderr)
        self.assertEqual((self.root / 'queue.log').read_text().count('add '), 1)

    def test_accept_failure_reopens_request(self):
        r = self.run_script('anchor-requests', 'accept', self.rid, '--anchor', 'as-3000', env={'QUEUE_FAIL': '1'}, ok=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.only_request()['status'], 'open')

    def test_accept_for_existing_worker_sends_task_and_notifies_requester(self):
        self.run_script('anchor-requests', 'accept', self.rid, '--to', 'w-oq')
        prompts = [c for c in self.herdr_calls() if c[:2] == ['agent', 'prompt']]
        self.assertEqual(prompts[-2][2], 'w-oq')
        self.assertIn('поправить OQ', prompts[-2][3])
        self.assertEqual(prompts[-1][2], 'w-me')
        self.assertIn('ПРИНЯТ', prompts[-1][3])

    def test_reject_needs_reason_and_tells_requester(self):
        self.assertNotEqual(self.run_script('anchor-requests', 'reject', self.rid, ok=False).returncode, 0)
        self.run_script('anchor-requests', 'reject', self.rid, '--reason', 'делай сам')
        req = self.only_request()
        self.assertEqual((req['status'], req['closed']['reason']), ('rejected', 'делай сам'))
        last = [c for c in self.herdr_calls() if c[:2] == ['agent', 'prompt']][-1]
        self.assertIn('ОТКЛОНЁН', last[3])
        self.assertIn('делай сам', last[3])
        self.assertIn('открытых запросов нет', self.run_script('anchor-requests', 'list').stdout)


class QueueLabelTests(Base):
    def setUp(self):
        super().setUp()
        with patch.dict(os.environ, {'ANCHOR_QUEUE_DIR': str(self.root / 'queue')}):
            self.q = load_script('anchor-queue')

    def topic(self, **kw):
        return {'anchor': 'as-2856', 'name': 'w-as-2856', 'label': 'AS-2856: базовый бизнес-процесс — сверка процесса и итогов',
                'trees': [{'repo': '/r', 'branch': 'feat/as-2856-x', 'path': '/p'}], **kw}

    def test_title_is_ticket_pane_and_up_to_four_words(self):
        self.assertEqual(self.q.tab_title(self.topic(), 'w8Q:p1'), 'AS-2856 w8Q:p1 базовый бизнес-процесс сверка процесса')
        self.assertEqual(self.q.tab_title(self.topic(label='as-2856'), 'w8Q:p1'), 'AS-2856 w8Q:p1')

    def test_workspace_follows_orchestrator_field_by_name_or_pane_id(self):
        agents = {'agents': [{'name': 'boss', 'pane_id': 'w2:p7', 'workspace_id': 'w2'},
                             {'name': 'w-other', 'pane_id': 'w5:p1', 'workspace_id': 'w5'}]}
        with patch.object(self.q, 'herdr_json', return_value=agents), \
                patch.dict(os.environ, {'HERDR_WORKSPACE_ID': 'wWRONG'}):
            self.assertEqual(self.q.parent_workspace('/r', 'boss'), 'w2')
            self.assertEqual(self.q.parent_workspace('/r', 'w2:p7'), 'w2')
            self.assertEqual(self.q.parent_workspace('/r', 'nobody'), 'wWRONG')  # запас — окружение

    def test_renamed_agent_prefix_still_counts_toward_ceiling(self):
        # имя агента остаётся «w-…»: подпись вкладки его не меняет
        self.assertTrue(self.topic()['name'].startswith(self.q.PREFIX))

    def test_foreign_repo_opens_under_its_source_workspace_and_moves_next_to_orchestrator(self):
        calls = []
        spaces = {'workspaces': [
            {'workspace_id': 'w2', 'worktree': {'repo_root': '/haq', 'repo_key': 'haq'}},
            {'workspace_id': 'w3', 'worktree': {'repo_root': '/other', 'repo_key': 'other'}},
            {'workspace_id': 'w8C', 'worktree': {'repo_root': '/r', 'repo_key': 'r'}},
            {'workspace_id': 'w8Q', 'worktree': {'repo_root': '/r', 'repo_key': 'r'}}]}

        def fake(*a):
            calls.append(a)
            if a[:2] == ('agent', 'list'):
                return {'agents': [{'name': 'boss', 'pane_id': 'w2:p7', 'workspace_id': 'w2'}]}
            if a[:2] == ('workspace', 'list'):
                return spaces
            if a[:2] == ('worktree', 'list'):
                return {'source': {'source_workspace_id': 'w8C'}}
            if a[:2] == ('worktree', 'open'):
                return {'root_pane': {'pane_id': 'w8Q:p1'}}
            if a[:2] == ('pane', 'get'):
                return {'pane': {'workspace_id': 'w8Q', 'tab_id': 'w8Q:t1'}}
        moved = []
        t = self.topic(orchestrator='boss')
        with patch.object(self.q, 'herdr_json', side_effect=fake), \
                patch.object(self.q, 'herdr_socket', side_effect=lambda m, p: moved.append((m, p)) or True):
            pane = self.q.open_under_orchestrator(t['trees'][0], t, '/p')
        self.assertEqual(pane, 'w8Q:p1')
        opened = [c for c in calls if c[:2] == ('worktree', 'open')][0]
        self.assertEqual(opened[opened.index('--label') + 1], t['name'])
        self.assertEqual(opened[opened.index('--workspace') + 1], 'w8C')  # не w2: оно бы дало worktree_not_found
        self.assertEqual(moved, [('workspace.move_block', {'workspace_ids': ['w8Q'], 'before_workspace_id': 'w3'})])

    def test_same_repo_opens_directly_under_orchestrator(self):
        calls = []

        def fake(*a):
            calls.append(a)
            if a[:2] == ('agent', 'list'):
                return {'agents': [{'name': 'boss', 'pane_id': 'w2:p7', 'workspace_id': 'w2'}]}
            if a[:2] == ('workspace', 'list'):
                return {'workspaces': [{'workspace_id': 'w2', 'worktree': {'repo_root': '/r'}}]}
            return {'root_pane': {'pane_id': 'w2:p9'}}
        t = self.topic(orchestrator='boss', workspace_label='Аналитик')
        with patch.object(self.q, 'herdr_json', side_effect=fake):
            self.assertEqual(self.q.open_under_orchestrator(t['trees'][0], t, '/p'), 'w2:p9')
        opened = [c for c in calls if c[:2] == ('worktree', 'open')][0]
        self.assertEqual(opened[opened.index('--label') + 1], 'Аналитик')
        self.assertEqual(opened[opened.index('--workspace') + 1], 'w2')

    def test_label_panel_preserves_workspace_and_writes_tab_marker(self):
        tree = self.root / 'tree'
        subprocess.run(['git', 'init', '-q', str(tree)], check=True)
        with patch.dict(os.environ, self.env):
            self.q.label_panel(self.topic(), 'w9:p1', str(tree))
        title = 'AS-2856 w9:p1 базовый бизнес-процесс сверка процесса'
        self.assertEqual((tree / '.anchor' / 'tab-title').read_text().strip(), title)
        calls = self.herdr_calls()
        self.assertIn(['tab', 'rename', 'w9:t1', title], calls)
        self.assertFalse(any(c[:2] == ['workspace', 'rename'] for c in calls))
        self.assertIn('/.anchor/tab-title', (tree / '.git' / 'info' / 'exclude').read_text())


class HookTests(Base):
    def test_session_start_keeps_queue_title_instead_of_bd_title(self):
        main = self.root / 'main'
        subprocess.run(['git', 'init', '-q', '-b', 'main', str(main)], check=True)
        g = lambda *a: subprocess.run(['git', '-C', str(main), '-c', 'user.name=t', '-c', 'user.email=t@x.y', *a],
                                      check=True, capture_output=True)
        (main / '.beads').mkdir()
        g('commit', '-q', '--allow-empty', '-m', 'init')
        wt = self.root / 'wt'
        g('worktree', 'add', '-q', '-b', 'feat/aio-ab12-x', str(wt))
        env = {**self.env, 'HERDR_ENV': '1'}

        def title():
            self.log.unlink(missing_ok=True)
            subprocess.run(['sh', str(HOOK)], cwd=wt, env=env, capture_output=True, text=True)
            return [c[3] for c in self.herdr_calls() if c[:2] == ['tab', 'rename']]
        self.assertEqual(title(), ['Длинный заголовок якоря из beads'])
        (wt / '.anchor').mkdir(exist_ok=True)
        (wt / '.anchor' / 'tab-title').write_text('AS-1 w9:p1 суть\n')
        self.assertEqual(title(), ['AS-1 w9:p1 суть'])

    def test_main_tree_summary_lists_open_requests(self):
        self.request()
        main = self.root / 'main'
        subprocess.run(['git', 'init', '-q', '-b', 'main', str(main)], check=True)
        (main / '.beads').mkdir()
        subprocess.run(['git', '-C', str(main), '-c', 'user.name=t', '-c', 'user.email=t@x.y', 'commit', '-q',
                        '--allow-empty', '-m', 'i'], check=True)
        # Оркестратор этой панели — «orch» (ANCHOR_PARENT запросившего); панели нет в herdr.
        env = {**self.env, 'HERDR_ENV': '1', 'HERDR_PANE_ID': 'w2:p7', 'ANCHOR_ORCHESTRATOR': 'orch'}
        r = subprocess.run(['sh', str(HOOK)], cwd=main, env=env, capture_output=True, text=True)
        self.assertIn('Запросы воркеров ждут решения', r.stdout)
        self.assertIn(self.only_request()['id'], r.stdout)
        # Чужому оркестратору — не показываем.
        r = subprocess.run(['sh', str(HOOK)], cwd=main, env={**env, 'ANCHOR_ORCHESTRATOR': 'orch-aio'},
                           capture_output=True, text=True)
        self.assertNotIn('Запросы воркеров ждут решения', r.stdout)

    def test_main_tree_without_beads_still_shows_requests(self):
        self.request()
        main = self.root / 'main'
        subprocess.run(['git', 'init', '-q', '-b', 'main', str(main)], check=True)
        subprocess.run(['git', '-C', str(main), '-c', 'user.name=t', '-c', 'user.email=t@x.y', 'commit', '-q',
                        '--allow-empty', '-m', 'i'], check=True)
        env = {**self.env, 'HERDR_ENV': '1', 'HERDR_PANE_ID': 'w2:p7', 'ANCHOR_ORCHESTRATOR': 'orch'}
        r = subprocess.run(['sh', str(HOOK)], cwd=main, env=env, capture_output=True, text=True)
        self.assertIn(self.only_request()['id'], r.stdout)

    def test_hook_links_missing_plugin_commands_into_local_bin_only(self):
        stable = self.root / 'stable'
        stable.mkdir()
        for n in ('anchor-requests', 'worker-done'):
            (stable / n).write_text('#!/bin/sh\n')
            (stable / n).chmod(0o755)
        local = self.root / '.local' / 'bin'
        local.mkdir(parents=True)
        (local / 'worker-done').write_text('чужой файл')  # не трогаем
        repo = self.root / 'plain'
        subprocess.run(['git', 'init', '-q', str(repo)], check=True)
        env = {**self.env, 'ANCHOR_STABLE_SCRIPTS': str(stable)}
        subprocess.run(['sh', str(HOOK)], cwd=repo, env=env, capture_output=True, text=True)
        self.assertEqual(os.readlink(local / 'anchor-requests'), str(stable / 'anchor-requests'))
        self.assertEqual((local / 'worker-done').read_text(), 'чужой файл')
        self.assertFalse((local / 'anchor-queue').exists())  # в стабильном каталоге нет — ссылки нет
        (local / 'anchor-requests').unlink()
        subprocess.run(['sh', str(HOOK)], cwd=repo, env={**env, 'ANCHOR_LINK_BIN': '0'}, capture_output=True)
        self.assertFalse(os.path.lexists(local / 'anchor-requests'))


class PluginBinTests(Base):
    """bin/ плагина: Claude Code кладёт его в PATH Bash; Codex и agy получают его от запускателя."""
    BIN = SCRIPTS.parent / 'bin'

    def test_every_wrapper_runs_an_existing_script(self):
        names = sorted(p.name for p in self.BIN.iterdir())
        self.assertIn('anchor-requests', names)
        self.assertIn('anchor-request-worker', names)
        self.assertNotIn('worker-guard', names)  # ограда — по своему пути, не по PATH
        for n in names:
            self.assertTrue(os.access(self.BIN / n, os.X_OK), n)
            self.assertTrue(os.access(SCRIPTS / n, os.X_OK), n)
        r = subprocess.run([str(self.BIN / 'anchor-requests'), 'list'], capture_output=True, text=True, env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('открытых запросов нет', r.stdout)

    def test_list_mine_shows_only_own_and_unaddressed(self):
        for orch in ('orch', 'orch-aio'):
            self.request(env={'ANCHOR_PARENT': orch})
        f = sorted((self.root / 'requests').glob('rq-*.json'))[0]
        r = json.loads(f.read_text())
        r.update(id='rq-noaddr', orchestrator='')  # без адресата — видят все
        (self.root / 'requests' / 'rq-noaddr.json').write_text(json.dumps(r))
        out = self.run_script('anchor-requests', 'list', '--mine',
                              env={'HERDR_PANE_ID': 'w2:p7', 'ANCHOR_ORCHESTRATOR': 'orch'}).stdout
        rs = {json.loads(f.read_text())['id']: json.loads(f.read_text()).get('orchestrator')
              for f in (self.root / 'requests').glob('rq-*.json')}
        shown = {rid for rid in rs if rid in out}
        self.assertEqual({rs[r] or '' for r in shown}, {'orch', ''})
        self.assertIn('разобрать:', out)

    def test_list_mine_matches_pane_id_of_named_orchestrator(self):
        # Агент панели w9:p1 зовётся «w-me» (заглушка herdr), а тема писала адресатом pane_id.
        self.request(env={'ANCHOR_PARENT': 'w9:p1'})
        self.request(env={'ANCHOR_PARENT': 'orch-aio'})
        out = self.run_script('anchor-requests', 'list', '--mine', '--brief').stdout
        self.assertEqual(len(out.strip().splitlines()), 1, out)
        rid = [json.loads(f.read_text()) for f in (self.root / 'requests').glob('rq-*.json')]
        self.assertIn([r['id'] for r in rid if r['orchestrator'] == 'w9:p1'][0], out)


class QueuePathAndPlanTests(QueueLabelTests):
    def test_codex_and_agy_workers_get_plugin_bin_on_path(self):
        (self.root / 'codex').mkdir()
        t = self.topic(orchestrator='boss', kind='codex')
        t['trees'][0]['repo'] = str(self.root)
        with patch.dict(os.environ, {'CODEX_HOME': str(self.root / 'codex'), 'PATH': '/usr/bin:/bin'}):
            args = self.q.codex_args(t, str(self.root), 'w9:p1')
        path = [a for a in args if a.startswith('shell_environment_policy.set.PATH=')][0]
        self.assertEqual(json.loads(path.split('=', 1)[1]), f'{self.q.BIN}:/usr/bin:/bin')
        t['kind'] = 'agy'
        with patch.object(self.q, 'HOME', str(self.root)), patch.object(self.q, 'sh'), \
                patch.object(self.q, 'wait_kind'), patch.object(self.q, 'write_agy_hooks'):
            self.q.start_agy(t, str(self.root), 'w9:p1')
        launcher = (self.root / '.anchor' / 'agy' / 'w-as-2856.sh').read_text()
        self.assertIn(f'export PATH={self.q.BIN}:"$PATH"', launcher)
        self.assertTrue(os.path.isfile(os.path.join(self.q.BIN, 'worker-done')))

    def test_foreign_repo_without_workspace_opens_by_cwd(self):
        calls = []

        def fake(*a):
            calls.append(a)
            if a[:2] == ('agent', 'list'):
                return {'agents': [{'name': 'boss', 'pane_id': 'w2:p7', 'workspace_id': 'w2'}]}
            if a[:2] == ('workspace', 'list'):
                return {'workspaces': [{'workspace_id': 'w2', 'worktree': {'repo_root': '/haq', 'repo_key': 'haq'}},
                                       {'workspace_id': 'w8X', 'worktree': {'repo_root': '/r', 'repo_key': 'r'}}]}
            if a[:2] == ('worktree', 'list'):
                return {'source': {'repo_root': '/r'}}  # пространства репо нет
            if a[:2] == ('worktree', 'open'):
                return {'root_pane': {'pane_id': 'w8X:p1'}}
            if a[:2] == ('pane', 'get'):
                return {'pane': {'workspace_id': 'w8X'}}
        t = self.topic(orchestrator='boss')
        with patch.object(self.q, 'herdr_json', side_effect=fake), \
                patch.object(self.q, 'herdr_socket', return_value=True):
            plan = self.q.open_plan(t['trees'][0], t)
            self.assertEqual(plan['where'], ['--cwd', '/r'])
            self.assertEqual(self.q.open_under_orchestrator(t['trees'][0], t, '/p'), 'w8X:p1')
        opened = [c for c in calls if c[:2] == ('worktree', 'open')][0]
        self.assertEqual(opened[2:4], ('--cwd', '/r'))
        self.assertNotIn('--workspace', opened)


if __name__ == '__main__':
    unittest.main()
