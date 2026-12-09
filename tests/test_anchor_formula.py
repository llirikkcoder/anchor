"""anchor-formula на формулах bd: молекула в трекере + тема anchor-queue.

Трекер — свой bd в каталоге теста (BEADS_DIR), HOME подменён. Данные синтетические.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
FORMULA = ROOT / 'scripts' / 'anchor-formula'
EXAMPLE = ROOT / 'templates' / 'formulas' / 'bugfix.formula.toml'

NO_ANCHOR = '''formula = "bare"
type = "workflow"
description = "без темы"
[vars.x]
required = true
[[steps]]
id = "a"
title = "шаг {{x}}"
'''


@unittest.skipUnless(shutil.which('bd'), 'нужен bd')
class FormulaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        base = Path(cls.tmp.name).resolve()
        cls.home = base / 'home'
        cls.home.mkdir()
        cls.repo = base / 'repo'
        cls.repo.mkdir()
        cls.env = {**os.environ, 'HOME': str(cls.home), 'BEADS_DIR': str(cls.repo / '.beads'),
                   'GIT_CONFIG_GLOBAL': os.devnull}
        cls.git('init', '-q')
        cls.git('config', 'beads.role', 'maintainer')
        r = subprocess.run(['bd', 'init', '--prefix', 'tst', '--quiet'], cwd=cls.repo, env=cls.env,
                           capture_output=True, text=True, stdin=subprocess.DEVNULL)
        assert r.returncode == 0, r.stderr
        (cls.repo / '.beads' / 'formulas').mkdir(exist_ok=True)
        (cls.repo / '.beads' / 'formulas' / 'bare.formula.toml').write_text(NO_ANCHOR)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    @classmethod
    def git(cls, *a):
        subprocess.run(['git', '-C', str(cls.repo), *a], check=True, env=cls.env, capture_output=True)

    def run_f(self, *args):
        return subprocess.run([str(FORMULA), *args], cwd=self.repo, env=self.env, capture_output=True,
                              text=True, stdin=subprocess.DEVNULL, timeout=120)

    def bd(self, *args):
        r = subprocess.run(['bd', *args, '--json'], cwd=self.repo, env=self.env, capture_output=True,
                           text=True, stdin=subprocess.DEVNULL, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout or 'null')

    def count(self):
        return len(self.bd('list', '--all', '--limit', '0') or [])

    def setUp(self):
        r = self.run_f('install')
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_install_keeps_own_version(self):
        dest = self.home / '.beads' / 'formulas' / 'bugfix.formula.toml'
        self.assertEqual(dest.read_bytes(), EXAMPLE.read_bytes())
        self.assertIn('уже стоит', self.run_f('install').stdout)
        dest.write_text(EXAMPLE.read_text() + '\n# своя правка\n')
        self.assertIn('не трогаю', self.run_f('install').stdout)
        self.assertIn('своя правка', dest.read_text())
        self.run_f('install', '--force')
        self.assertEqual(dest.read_bytes(), EXAMPLE.read_bytes())

    def test_errors_leave_tracker_untouched(self):
        before = self.count()
        r = self.run_f('apply', 'bugfix', '--var', 'ticket=AS-1')
        self.assertEqual(r.returncode, 2)
        self.assertIn('обязательные переменные: what', r.stderr)
        r = self.run_f('apply', 'bugfix', '--var', 'ticket=AS-1', '--var', 'what=w', '--var', 'lishnee=1')
        self.assertEqual(r.returncode, 2)
        self.assertIn('не знает переменных: lishnee', r.stderr)
        r = self.run_f('apply', 'bare', '--var', 'x=1')
        self.assertEqual(r.returncode, 2)
        self.assertIn('нет таблицы [anchor]', r.stderr)
        r = self.run_f('apply', 'bugfix', '--var', 'ticket=AS-1', '--var', 'what=w', '--dry-run')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('"anchor": "<корень>"', r.stdout)
        self.assertEqual(self.count(), before)

    def test_apply_pours_molecule_and_topic(self):
        out = Path(self.tmp.name) / 'topic.json'
        r = self.run_f('apply', 'bugfix', '--var', 'ticket=AS-7', '--var', 'what=падает вход', '--out', str(out))
        self.assertEqual(r.returncode, 0, r.stderr)
        t = json.loads(out.read_text())
        root = t['anchor']
        self.assertEqual(t['formula'], 'bugfix')
        self.assertEqual(t['label'], 'AS-7 падает вход')
        self.assertEqual(t['trees'][0]['repo'], str(self.repo))
        self.assertEqual(t['trees'][0]['branch'], f'fix/AS-7-{root}')
        self.assertIn(f'bd ready --mol {root}', t['prompt'])
        self.assertIn('Воспроизвести AS-7', t['prompt'])
        self.assertEqual(t['format'], 1)
        self.assertIn('.anchor/specs.md', t['prompt'])
        # Шаги — задачи трекера; первая готовая — repro.
        ready = self.bd('ready', '--mol', root)
        titles = [s['issue']['title'] for s in ready['steps']
                  if s['issue']['issue_type'] != 'molecule' and s['parallel_info']['is_ready']]
        self.assertEqual(titles, ['Воспроизвести AS-7 падающим сценарием на синтетике'])

    def test_root_stays_open_until_acceptance(self):
        """Якорь закрывает приёмка: после шага «сдать» корень открыт, после «принять» — закрыт."""
        out = Path(self.tmp.name) / 'topic2.json'
        r = self.run_f('apply', 'bugfix', '--var', 'ticket=AS-8', '--var', 'what=w', '--out', str(out))
        self.assertEqual(r.returncode, 0, r.stderr)
        root = json.loads(out.read_text())['anchor']

        def next_step():
            d = self.bd('ready', '--mol', root)
            return [s['issue'] for s in d['steps'] if s['issue']['issue_type'] != 'molecule'
                    and s['parallel_info']['is_ready'] and s['issue']['status'] == 'open'][0]
        for _ in range(4):  # repro, fix, check, done — шаги воркера
            self.bd('close', next_step()['id'])
        self.assertNotEqual(self.bd('show', root)[0]['status'], 'closed')
        last = next_step()
        self.assertIn('Принять', last['title'])
        self.bd('close', last['id'])
        self.assertEqual(self.bd('show', root)[0]['status'], 'closed')


if __name__ == '__main__':
    unittest.main()
