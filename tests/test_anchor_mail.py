"""anchor-mail: письмо лежит файлом, хук подмешивает его в контекст. Данные синтетические."""
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'scripts'
HOOK = ROOT / 'hooks' / 'anchor-mail-hook.sh'


def load_script(name):
    loader = importlib.machinery.SourceFileLoader('t_' + name.replace('-', '_'), str(SCRIPTS / name))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = module
    loader.exec_module(module)
    return module


M = load_script('anchor-mail')


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name).resolve()
        self.mail = base / 'mail'
        self.tree = base / 'wt' / 'TST-1-x'
        self.tree.mkdir(parents=True)
        self.env = patch.dict(os.environ, {'ANCHOR_MAIL_DIR': str(self.mail),
                                           'CLAUDE_PROJECT_DIR': str(self.tree)})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def hook(self, payload, event='PostToolUse'):
        with patch('sys.stdin', io.StringIO(json.dumps(payload))), \
             patch('sys.stdout', new_callable=io.StringIO) as out:
            self.assertEqual(M.cmd_hook([event]), 0)
        return out.getvalue()


class MailTest(Base):
    def test_hook_injects_once_then_silent(self):
        M.deliver(str(self.tree), 'w2:p7', 'От оркестратора w2:p7: стоп, не трогай X')
        out = json.loads(self.hook({'hook_event_name': 'PostToolUse', 'session_id': 's'}))
        ctx = out['hookSpecificOutput']['additionalContext']
        self.assertEqual(out['hookSpecificOutput']['hookEventName'], 'PostToolUse')
        self.assertIn('не трогай X', ctx)
        self.assertIn('от w2:p7', ctx)
        self.assertEqual(self.hook({'hook_event_name': 'PostToolUse'}), '')
        box = self.mail / M.slug(str(self.tree))
        self.assertEqual(list((box / 'new').glob('*.json')), [])
        self.assertEqual(len(list((box / 'read').glob('*.json'))), 1)

    def test_subagent_does_not_take_mail(self):
        M.deliver(str(self.tree), 'w2:p7', 'для сессии, не для субагента')
        self.assertEqual(self.hook({'hook_event_name': 'PostToolUse', 'agent_id': 'a1'}), '')
        self.assertIn('для сессии', self.hook({'hook_event_name': 'UserPromptSubmit'}))

    def test_other_tree_mail_not_taken(self):
        other = self.tree.parent / 'TST-2-y'
        other.mkdir()
        M.deliver(str(other), 'w2:p7', 'чужое')
        self.assertEqual(self.hook({}), '')

    def test_limit_per_turn_and_truncation(self):
        for i in range(M.PER_TURN + 2):
            M.deliver(str(self.tree), 'w2:p7', f'письмо {i} ' + 'я' * (M.PER_MESSAGE + 50))
        ctx = json.loads(self.hook({}))['hookSpecificOutput']['additionalContext']
        self.assertIn('Ещё непрочитанных: 2', ctx)
        self.assertIn('обрезано', ctx)
        ctx2 = json.loads(self.hook({}))['hookSpecificOutput']['additionalContext']
        self.assertNotIn('Ещё непрочитанных', ctx2)

    def test_broken_stdin_is_silent_zero(self):
        M.deliver(str(self.tree), 'w2:p7', 'x')
        with patch('sys.stdin', io.StringIO('не json')), \
             patch('sys.stdout', new_callable=io.StringIO) as out:
            self.assertEqual(M.cmd_hook(['PostToolUse']), 0)
        self.assertIn('x', out.getvalue())   # битый stdin — не повод терять письмо

    def test_resolve_by_name_and_path(self):
        panes = [{'pane_id': 'w9:p1', 'name': 'w-tst-1', 'cwd': str(self.tree), 'agent_status': 'idle'}]
        with patch.object(M, 'run', return_value=''):
            self.assertEqual(M.resolve('w-tst-1', panes)[0], str(self.tree))
            self.assertEqual(M.resolve('w9:p1', panes)[1]['pane_id'], 'w9:p1')
            self.assertEqual(M.resolve(str(self.tree), panes), (str(self.tree), None))
            self.assertEqual(M.resolve('w-нет', panes), ('', None))

    def test_send_unknown_recipient_fails(self):
        with patch.object(M, 'herdr_panes', return_value=[]), \
             patch('sys.stderr', new_callable=io.StringIO) as err:
            self.assertEqual(M.cmd_send(['w-нет', 'текст']), 2)
        self.assertIn('нет такого агента', err.getvalue())
        self.assertFalse(self.mail.exists())

    def test_send_wake_prompts_idle_pane_only(self):
        panes = [{'pane_id': 'w9:p1', 'name': 'w-tst-1', 'cwd': str(self.tree),
                  'agent_status': 'idle', 'agent': 'claude'}]
        calls = []

        def fake_run(cmd, **kw):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, '', '')

        with patch.object(M, 'herdr_panes', return_value=panes), \
             patch.object(M, 'run', return_value=''), \
             patch.object(M.subprocess, 'run', side_effect=fake_run), \
             patch('sys.stdout', new_callable=io.StringIO):
            self.assertEqual(M.cmd_send(['w-tst-1', 'проверь', '--wake', '--from', 'w2:p7']), 0)
            panes[0]['agent_status'] = 'working'
            self.assertEqual(M.cmd_send(['w-tst-1', 'ещё', '--wake']), 0)
        self.assertEqual(calls, [['herdr', 'agent', 'prompt', 'w9:p1', '📬 почта']])
        self.assertEqual(len(list((self.mail / M.slug(str(self.tree)) / 'new').glob('*.json'))), 2)


class HookScriptTest(Base):
    def run_hook(self, cwd):
        env = dict(os.environ, CLAUDE_PROJECT_DIR=str(cwd))
        return subprocess.run(['sh', str(HOOK), 'PostToolUse'], input='{}', capture_output=True,
                              text=True, env=env, cwd=str(cwd), timeout=30)

    def test_no_mail_exits_silently(self):
        r = self.run_hook(self.tree)
        self.assertEqual((r.returncode, r.stdout), (0, ''))

    def test_shell_slug_matches_python_for_cyrillic_path(self):
        tree = self.tree.parent / 'Тема с пробелом'
        tree.mkdir()
        M.deliver(str(tree), 'w2:p7', 'дошло')
        r = self.run_hook(tree)
        self.assertEqual(r.returncode, 0)
        self.assertIn('дошло', r.stdout)


if __name__ == '__main__':
    unittest.main()
