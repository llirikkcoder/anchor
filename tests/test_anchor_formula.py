"""anchor-formula: TOML-шаблон работы разворачивается в тему anchor-queue. Данные синтетические."""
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
sys.path.insert(0, str(SCRIPTS))


def load_script(name):
    loader = importlib.machinery.SourceFileLoader('t_' + name.replace('-', '_'), str(SCRIPTS / name))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = module
    loader.exec_module(module)
    return module


F = load_script('anchor-formula')

FORMULA = '''
description = "проверка"
prompt = """
Тикет {ticket}: {what}. Скобки {{как есть}}.
"""

[vars.ticket]
help = "код"
required = true
[vars.what]
default = "по умолчанию для {ticket}"

[topic]
label = "{ticket} {what}"
trees = [{ repo = "{repo_root}", branch = "fix/{anchor_slug}", path = "{repo_parent}/wt/{anchor_slug}" }]

[[steps]]
id = "b"
title = "второй"
needs = ["a"]
[[steps]]
id = "a"
title = "первый для {ticket}"
'''


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name).resolve()
        self.repo = base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        self.fdir = base / 'formulas'
        self.fdir.mkdir()
        (self.fdir / 'fx.toml').write_text(FORMULA, encoding='utf-8')
        self.env = patch.dict(os.environ, {'ANCHOR_FORMULAS_DIR': str(self.fdir),
                                           'HOME': str(base / 'home')})
        self.env.start()
        self.out = base / 'topic.json'

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def apply(self, *args):
        with patch('sys.stdout', new_callable=io.StringIO):
            F.cmd_apply('fx', ['--anchor', 'tst-ab1c.2', '--repo', str(self.repo),
                               '--out', str(self.out), *args])
        return json.loads(self.out.read_text(encoding='utf-8'))


class FormulaTest(Base):
    def test_apply_renders_topic_vars_defaults_and_ordered_steps(self):
        t = self.apply('--var', 'ticket=TST-9')
        self.assertEqual(t['anchor'], 'tst-ab1c.2')
        self.assertEqual(t['label'], 'TST-9 по умолчанию для TST-9')
        tr = t['trees'][0]
        self.assertEqual(tr['repo'], str(self.repo))
        self.assertEqual(tr['branch'], 'fix/tst-ab1c-2')
        self.assertEqual(tr['path'], str(self.repo.parent / 'wt' / 'tst-ab1c-2'))
        self.assertIn('Тикет TST-9', t['prompt'])
        self.assertIn('{как есть}', t['prompt'])
        self.assertLess(t['prompt'].index('[a] первый для TST-9'), t['prompt'].index('[b] второй (после: a)'))
        self.assertEqual(t['formula'], 'fx')

    def test_missing_required_var_is_error_and_no_file(self):
        with self.assertRaisesRegex(F.Fail, 'не заданы: ticket'):
            self.apply()
        self.assertFalse(self.out.exists())

    def test_unknown_var_is_error(self):
        with self.assertRaisesRegex(F.Fail, 'не знает переменных: tikcet'):
            self.apply('--var', 'ticket=TST-9', '--var', 'tikcet=опечатка')

    def test_topic_validated_by_anchor_queue(self):
        """Тема в main запрещена очередью — формула её не выпустит."""
        (self.fdir / 'fx.toml').write_text(FORMULA.replace('fix/{anchor_slug}', 'main'), encoding='utf-8')
        with self.assertRaisesRegex(F.Fail, 'не прошла проверку anchor-queue'):
            self.apply('--var', 'ticket=TST-9')
        self.assertFalse(self.out.exists())

    def test_prompt_after_table_is_caught(self):
        bad = FORMULA.replace('[vars.ticket]', '[vars.ticket]\nprompt = "потеряется"', 1)
        (self.fdir / 'fx.toml').write_text(bad, encoding='utf-8')
        with self.assertRaisesRegex(F.Fail, 'лишний ключ prompt'):
            self.apply('--var', 'ticket=TST-9')

    def test_steps_cycle_and_unknown_need(self):
        with self.assertRaisesRegex(F.Fail, 'в круг'):
            F.order_steps([{'id': 'a', 'needs': ['b']}, {'id': 'b', 'needs': ['a']}])
        with self.assertRaisesRegex(F.Fail, 'такого шага нет'):
            F.order_steps([{'id': 'a', 'needs': ['z']}])

    def test_search_order_project_overrides_plugin(self):
        proj = self.repo / '.anchor' / 'formulas'
        proj.mkdir(parents=True)
        (proj / 'bugfix.toml').write_text('description = "своя"\n', encoding='utf-8')
        with patch.dict(os.environ, {'ANCHOR_FORMULAS_DIR': ''}):
            found = F.find_all(str(self.repo))
        self.assertEqual(found['bugfix'][0], proj / 'bugfix.toml')
        self.assertEqual(found['bugfix'][1], ROOT / 'templates' / 'formulas' / 'bugfix.toml')

    def test_shipped_bugfix_example_renders(self):
        with patch.dict(os.environ, {'ANCHOR_FORMULAS_DIR': ''}), \
             patch('sys.stdout', new_callable=io.StringIO):
            F.cmd_apply('bugfix', ['--anchor', 'tst-ab1c', '--repo', str(self.repo), '--out', str(self.out),
                                   '--var', 'ticket=TST-1', '--var', 'what=падает вход'])
        t = json.loads(self.out.read_text(encoding='utf-8'))
        self.assertIn('Тикет TST-1: падает вход', t['prompt'])
        self.assertIn('[repro]', t['prompt'])
        self.assertEqual(t['trees'][0]['branch'], 'fix/TST-1-tst-ab1c')


if __name__ == '__main__':
    unittest.main()
