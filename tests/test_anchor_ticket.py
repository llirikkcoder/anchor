"""anchor-ticket: факты тикета из git, тегов, herdr, bd и проектных источников. Данные синтетические."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'anchor-ticket'


class Ticket(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.origin = self.root / 'origin.git'
        self.repo = self.root / 'repo'
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        subprocess.run(['git', 'init', '-q', '--bare', '-b', 'main', str(self.origin)], check=True)
        subprocess.run(['git', 'clone', '-q', str(self.origin), str(self.repo)], check=True, capture_output=True)
        self.git('config', 'user.name', 't')
        self.git('config', 'user.email', 't@example.invalid')
        self.git('commit', '-q', '--allow-empty', '-m', 'base')
        self.git('push', '-q', 'origin', 'HEAD:main')
        self.write_tool('herdr', "echo '{\"result\":{\"agents\":[]}}'")
        self.write_tool('bd', 'echo "[]"')

    def git(self, *a):
        return subprocess.run(['git', '-C', str(self.repo), *a], check=True, capture_output=True, text=True)

    def write_tool(self, name, body):
        p = self.bin / name
        p.write_text('#!/bin/sh\n' + body + '\n')
        p.chmod(0o755)

    def merge_to_main(self, msg):
        self.git('commit', '-q', '--allow-empty', '-m', msg)
        self.git('push', '-q', 'origin', 'HEAD:main')
        self.git('fetch', '-q', 'origin')

    def run_ticket(self, *args):
        env = dict(os.environ, PATH=f'{self.bin}:{os.environ["PATH"]}')
        env.pop('ANCHOR_DEPLOY_TAG_GLOB', None)
        return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=self.repo, env=env,
                              capture_output=True, text=True, timeout=60)

    def test_merged_and_deployed(self):
        self.merge_to_main('TST-5: правка')
        self.git('tag', 'yc-2026-12-01', 'origin/main')
        self.write_tool('herdr', "echo '{\"result\":{\"agents\":[{\"pane_id\":\"w8H\",\"name\":\"w-tst5\","
                                 "\"cwd\":\"/x/TST-5-fix\",\"agent_status\":\"idle\"}]}}'")
        self.write_tool('bd', "echo '[{\"id\":\"p-1\",\"title\":\"TST-5: правка\",\"status\":\"open\",\"assignee\":\"Ann\"},"
                              "{\"id\":\"p-2\",\"title\":\"TST-55: другой\",\"status\":\"open\"}]'")
        out = self.run_ticket('TST-5')
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('коммитов в origin/main: 1', out.stdout)
        self.assertIn('тег (шаблон yc-2*): yc-2026-12-01', out.stdout)
        self.assertIn('слито, не выкачено: нет', out.stdout)
        self.assertIn('w8H', out.stdout)
        self.assertIn('p-1', out.stdout)
        self.assertNotIn('p-2', out.stdout)
        self.assertIn('ИТОГ: TST-5: слито, выкачено в yc-2026-12-01', out.stdout)
        self.assertIn('ArtifactData', out.stdout)
        js = json.loads(self.run_ticket('TST-5', '--json').stdout)
        self.assertEqual(js['deploy']['data']['tag'], 'yc-2026-12-01')

    def test_merged_not_deployed(self):
        self.merge_to_main('TST-6: раз')
        self.git('tag', 'yc-2026-12-01', 'origin/main')
        self.merge_to_main('TST-6: два')
        out = self.run_ticket('TST-6')
        self.assertIn('коммитов в origin/main: 2', out.stdout)
        self.assertRegex(out.stdout, r'слито, не выкачено: [0-9a-f]{9}\n')
        self.assertIn('ни один тег не содержит последний коммит тикета', out.stdout)
        self.assertIn('ИТОГ: TST-6: слито, не выкачено', out.stdout)

    def test_merged_no_tags_at_all(self):
        self.merge_to_main('TST-7: правка')
        out = self.run_ticket('TST-7')
        self.assertIn('нет данных: тегов по шаблону yc-2* нет', out.stdout)

    def test_only_branch(self):
        self.git('checkout', '-q', '-b', 'feat/TST-8-x')
        (self.repo / 'f.txt').write_text('x')
        self.git('add', 'f.txt')
        self.git('commit', '-q', '-m', 'TST-8: в ветке')
        self.git('push', '-q', 'origin', 'feat/TST-8-x')
        self.git('checkout', '-q', 'main')
        out = self.run_ticket('TST-8')
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('коммитов с кодом в origin/main: 0', out.stdout)
        self.assertIn('ветка feat/TST-8-x: НЕ слита', out.stdout)
        self.assertIn('ветка origin/feat/TST-8-x: НЕ слита', out.stdout)
        self.assertIn('ветка feat/TST-8-x не слита', out.stdout.split('ИТОГ:')[1].replace('origin/', ''))

    def test_project_source_fails_rest_printed(self):
        self.merge_to_main('TST-9: правка')
        d = self.repo / '.anchor' / 'ticket-sources'
        d.mkdir(parents=True)
        for name, body in (('bad', 'echo частично\necho "трекер лёг" >&2\nexit 3'),
                           ('good', 'echo "статус: READY FOR TEST для $1"')):
            (d / name).write_text('#!/bin/sh\n' + body + '\n')
            (d / name).chmod(0o755)
        (d / 'notes.txt').write_text('не исполняемый')
        out = self.run_ticket('TST-9')
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('--- bad\nнет данных: код выхода 3: трекер лёг', out.stdout)
        self.assertIn('--- good\nстатус: READY FOR TEST для TST-9', out.stdout)
        self.assertNotIn('notes.txt', out.stdout)
        self.assertIn('коммитов в origin/main: 1', out.stdout)
        self.assertIn('good: статус: READY FOR TEST', out.stdout)

    def test_summary_stays_short_on_big_ticket(self):
        self.merge_to_main('TST-11: правка')
        items = [{'id': f'p-{i}', 'title': f'TST-11: шаг {i}', 'status': st}
                 for i, st in enumerate(['open', 'in_progress', 'open', 'closed'])]
        self.write_tool('bd', "echo '" + json.dumps(items, ensure_ascii=False) + "'")
        d = self.repo / '.anchor' / 'ticket-sources'
        d.mkdir(parents=True)
        for name, body in (('stand', "echo '{\"version\":\"yc-2026-12-11f\"}'"),
                           ('tracker', 'echo "' + 'длинный статус ' * 20 + '"\necho "вторая строка"')):
            (d / name).write_text('#!/bin/sh\n' + body + '\n')
            (d / name).chmod(0o755)
        out = self.run_ticket('TST-11').stdout
        itog = out.split('ИТОГ:')[1].strip()
        self.assertIn('beads: 2 open, 1 in_progress, 1 closed', itog)
        self.assertNotIn('p-0', itog)
        self.assertIn('stand: yc-2026-12-11f', itog)
        self.assertNotIn('"version"', itog)
        self.assertNotIn('вторая строка', itog)
        tracker = [x for x in itog.split(', ') if x.startswith('tracker:')][0]
        self.assertLessEqual(len(tracker), len('tracker: ') + 81)
        self.assertTrue(tracker.rstrip('.').endswith('…'))
        # полный вывод источников и список задач — в разделах, не в ИТОГ
        self.assertIn('p-0', out)
        self.assertIn('вторая строка', out)

    def test_unknown_code_and_bad_code(self):
        out = self.run_ticket('TST-404')
        self.assertEqual(out.returncode, 1)
        self.assertIn('коммитов с кодом в origin/main: 0', out.stdout)
        self.assertIn('ИТОГ: TST-404: в git следов нет', out.stdout)
        bad = self.run_ticket('nonsense')
        self.assertEqual(bad.returncode, 2)

    def test_sources_down_do_not_crash(self):
        self.merge_to_main('TST-10: правка')
        self.write_tool('herdr', 'exit 1')
        self.write_tool('bd', 'echo "boom" >&2; exit 1')
        out = self.run_ticket('TST-10')
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('нет данных: herdr agent list не ответил', out.stdout)
        self.assertIn('нет данных: bd: boom', out.stdout)
        self.assertIn('коммитов в origin/main: 1', out.stdout)


if __name__ == '__main__':
    unittest.main()
