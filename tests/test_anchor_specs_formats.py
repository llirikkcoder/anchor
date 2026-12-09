"""anchor-specs (исполняемые сценарии) и версии форматов (anchor_formats).

Контрактный тест форматов: каждый образец из tests/fixtures/formats читается
всеми читателями. Сменил формат — подними номер, допиши апгрейдер и положи
образец прежней версии сюда.
"""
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
from contextlib import redirect_stdout

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'scripts'
FIX = ROOT / 'tests' / 'fixtures' / 'formats'
sys.path.insert(0, str(SCRIPTS))
import anchor_formats as F  # noqa: E402


def load_script(name):
    loader = importlib.machinery.SourceFileLoader('t2_' + name.replace('-', '_'), str(SCRIPTS / name))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = module
    loader.exec_module(module)
    return module


S = load_script('anchor-specs')
Q = load_script('anchor-queue')
ST = load_script('anchor-status')

SPEC = """# Спецификация: слот
Фича: слияния проекта идут по одному

## слот держит второе слияние
Дано: слот взят темой A
И: тема B готова
Когда: B сливается
Тогда: стоп с именем держателя
Проверка: true

## освобождение
Когда: A отпускает слот
Тогда: слот свободен
Проверка: echo сломано; exit 3

## ручной сценарий
Когда: человек смотрит
Тогда: видит
"""


class SpecsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name)
        env = {**os.environ, 'GIT_CONFIG_GLOBAL': os.devnull}
        self.git = lambda *a: subprocess.run(['git', '-C', str(self.repo), *a], check=True, env=env,
                                             capture_output=True, text=True).stdout
        self.git('init', '-q', '-b', 'main')
        self.git('config', 'user.name', 't'); self.git('config', 'user.email', 't@example.invalid')
        (self.repo / '.anchor').mkdir()
        self.file = self.repo / '.anchor' / 'specs.md'
        self.file.write_text(SPEC)

    def run_s(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = S.main(list(args))
        return rc, buf.getvalue()

    def test_parse_keeps_given_and_features(self):
        spec = S.parse(SPEC)
        self.assertEqual(spec['title'], 'слот')
        self.assertEqual(spec['features'], ['слияния проекта идут по одному'])
        first = spec['scenarios'][0]
        self.assertEqual(first['given'], ['слот взят темой A', 'тема B готова'])
        self.assertEqual(first['check'], 'true')

    def test_check_reports_each_state(self):
        rc, out = self.run_s('check', str(self.file))
        self.assertEqual(rc, 1)
        self.assertIn('1/3 зелёных', out)
        self.assertIn('✓ слот держит второе слияние', out)
        self.assertIn('✗ освобождение — код 3', out)
        self.assertIn('сломано', out)
        self.assertIn('○ ручной сценарий — не автоматизирован', out)

    def test_all_green_is_zero(self):
        self.file.write_text('## a\nКогда: x\nТогда: y\nПроверка: test -d .anchor\n')
        self.assertEqual(self.run_s('check', str(self.file))[0], 0)  # корень дерева — cwd проверки

    def test_bad_format_is_two(self):
        for text in ('## a\nКогда: x\n', '## a\nКогда: x\nТогда: y\n## a\nКогда: x\nТогда: y\n',
                     'Когда: x\n'):
            with self.subTest(text=text):
                self.file.write_text(text)
                self.assertEqual(self.run_s('check', str(self.file))[0], 2)

    def test_removed_scenarios_are_named(self):
        self.git('add', '.'); self.git('commit', '-qm', 'specs')
        self.file.write_text(SPEC.split('## освобождение')[0])
        rc, out = self.run_s('check', str(self.file), '--base', 'HEAD', '--json')
        d = json.loads(out)
        self.assertEqual(sorted(d['removed']), ['освобождение', 'ручной сценарий'])
        self.assertEqual((rc, d['passed'], d['total']), (0, 1, 1))

    def test_list_reads_without_running(self):
        self.file.write_text(SPEC.replace('echo сломано; exit 3', f'touch {self.repo}/ran'))
        rc, out = self.run_s('list', str(self.file))
        self.assertEqual(rc, 0)
        self.assertIn('  И: тема B готова', out)
        self.assertFalse((self.repo / 'ran').exists())

    def test_template_parses(self):
        rc, out = self.run_s('template')
        self.assertEqual(len(S.parse(out)['scenarios']), 1)


class FormatsTest(unittest.TestCase):
    def test_every_fixture_reads_with_every_reader(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d) / 'repo'
            subprocess.run(['git', 'init', '-q', str(repo)], check=True)
            for f in sorted(FIX.glob('topic-*.json')):
                with self.subTest(f=f.name):
                    p = Path(d) / f.name
                    p.write_text(f.read_text().replace('{repo}', str(repo)).replace('{wt}', d))
                    t = Q.load_topic(str(p))
                    self.assertEqual((t['format'], t['anchor']), (F.TOPIC, 'tst-abc1'))
            for f in sorted(FIX.glob('marker-*.json')):
                with self.subTest(f=f.name):
                    tree = Path(d) / f.stem
                    (tree / '.anchor').mkdir(parents=True)
                    (tree / '.anchor' / 'done.json').write_text(f.read_text())
                    m = ST.done_marker(tree)
                    self.assertEqual(m['format'], F.MARKER)
                    self.assertIsInstance(m['prs'], list)
                    self.assertTrue(Q.done_fresh(str(tree)))

    def test_newer_format_is_refused_loudly(self):
        with self.assertRaises(F.TooNew):
            F.upgrade_marker({'format': F.MARKER + 1})
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 't.json'
            p.write_text(json.dumps({'anchor': 'tst-abc1', 'format': F.TOPIC + 1}))
            with self.assertRaises(Q.Fail) as e:
                Q.load_topic(str(p))
            self.assertIn('обнови плагин', str(e.exception))

    def test_upgrade_does_not_mutate_input(self):
        d = {'anchor': 'x'}
        F.upgrade_marker(d)
        self.assertEqual(d, {'anchor': 'x'})


if __name__ == '__main__':
    unittest.main()
