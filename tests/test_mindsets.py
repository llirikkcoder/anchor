"""Ментальности ролей: хук подаёт техлиду его файл, очередь вписывает роль воркеру."""
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'scripts'
MINDS = ROOT / 'skills' / 'anchor' / 'mindsets'
HOOK = ROOT / 'hooks' / 'anchor-session-start.sh'
sys.path.insert(0, str(SCRIPTS))


def load_queue():
    loader = importlib.machinery.SourceFileLoader('t_anchor_queue_mind', str(SCRIPTS / 'anchor-queue'))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


Q = load_queue()


def git(*args, cwd):
    subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@x.y', *args], cwd=cwd,
                   check=True, capture_output=True)


class Files(unittest.TestCase):
    def test_each_mindset_fits_one_screen_and_has_all_sections(self):
        for name in ('techlead', 'reviewer', 'marketer', 'sales'):
            text = (MINDS / f'{name}.md').read_text(encoding='utf-8')
            self.assertLessEqual(len(text.splitlines()), 40, name)
            for section in ('Главный вопрос', 'Приоритеты по порядку', 'Чем жертвую',
                            'Не моё', 'Признаки, что ушёл с роли'):
                self.assertIn(section, text, name)


class MarketerReference(unittest.TestCase):
    """Справочник маркетолога: ментальность ссылается на него, роль — в roles.md."""

    def test_reference_exists_and_covers_boundaries(self):
        text = (ROOT / 'skills' / 'anchor' / 'marketing.md').read_text(encoding='utf-8')
        for section in ('Кому подчиняется', 'Старт: бриф от владельца', 'Что закрывает',
                        'Метрики', 'Как работает и сдаёт в Anchor', 'Сам не делает никогда'):
            self.assertIn(section, text)
        roles = (ROOT / 'skills' / 'anchor' / 'roles.md').read_text(encoding='utf-8')
        self.assertIn('| **Маркетолог** | постоянный воркер |', roles)


class SalesReference(unittest.TestCase):
    """Справочник продажника: разделы, граница с маркетологом, роль в roles.md."""

    def test_reference_exists_and_covers_boundaries(self):
        text = (ROOT / 'skills' / 'anchor' / 'sales.md').read_text(encoding='utf-8')
        for section in ('Кому подчиняется', 'Старт: бриф от владельца', 'Что закрывает',
                        'Метрики', 'Как работает и сдаёт в Anchor', 'Сам не делает никогда'):
            self.assertIn(section, text)
        roles = (ROOT / 'skills' / 'anchor' / 'roles.md').read_text(encoding='utf-8')
        self.assertIn('| **Продажник** | постоянный воркер |', roles)
        self.assertIn('## Продажник', roles)

    def test_lead_handoff_rule_same_in_sales_and_marketing(self):
        rule = 'До приёма продажами заявкой владеет маркетолог'
        for name in ('sales.md', 'marketing.md', 'roles.md'):
            text = (ROOT / 'skills' / 'anchor' / name).read_text(encoding='utf-8')
            self.assertIn(rule, ' '.join(text.split()), name)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        git('init', '-q', '-b', 'main', cwd=self.repo)
        git('commit', '-q', '--allow-empty', '-m', 'i', cwd=self.repo)

    def override(self, role, text):
        d = self.repo / '.anchor' / 'mindsets'
        d.mkdir(parents=True, exist_ok=True)
        (d / f'{role}.md').write_text(text, encoding='utf-8')


class Hook(Base):
    def setUp(self):
        super().setUp()
        bin_ = self.root / 'bin'
        bin_.mkdir()
        herdr = bin_ / 'herdr'
        herdr.write_text('#!/bin/sh\necho "{}"\n')
        herdr.chmod(0o755)
        self.env = dict(os.environ, PATH=f'{bin_}:/usr/bin:/bin', HOME=str(self.root),
                        ANCHOR_LINK_BIN='0', ANCHOR_REQUESTS_DIR=str(self.root / 'req'))

    def hook(self, cwd):
        return subprocess.run(['sh', str(HOOK)], cwd=cwd, env=self.env, input='{}',
                              capture_output=True, text=True).stdout

    def test_main_tree_gets_techlead_mindset(self):
        out = self.hook(self.repo)
        self.assertIn('Ментальность роли — техлид', out)
        self.assertIn('что сейчас стоит и кто это сдвинет', out)

    def test_worker_tree_gets_no_techlead_mindset(self):
        wt = self.root / 'wt'
        git('worktree', 'add', '-q', '-b', 'topic', str(wt), cwd=self.repo)
        self.assertNotIn('Ментальность роли', self.hook(wt))

    def test_project_mindset_wins_and_long_file_is_cut(self):
        self.override('techlead', '\n'.join(f'строка {i}' for i in range(1, 46)) + '\n')
        out = self.hook(self.repo)
        self.assertIn('строка 40', out)
        self.assertNotIn('строка 41', out)
        self.assertIn('целиком:', out)
        self.assertNotIn('что сейчас стоит', out)


class Queue(Base):
    def topic(self, **extra):
        return {'anchor': 'anc-abcd', 'kind': 'claude', 'orchestrator': 'o',
                'trees': [{'repo': str(self.repo), 'branch': 'topic', 'path': str(self.repo)}], **extra}

    def role(self, t):
        with patch.object(Q, 'policy', return_value=False):
            Q.write_role(t, str(self.repo), 'o')
        return (self.repo / 'CLAUDE.local.md').read_text(encoding='utf-8')

    def test_reviewer_mindset_written_into_role_file(self):
        text = self.role(self.topic(mindset='reviewer'))
        self.assertIn('Ты воркер темы anc-abcd', text)
        self.assertIn('# Ментальность: ревьюер', text)

    def test_marketer_general_role_written_with_its_limits(self):
        text = self.role(self.topic(mindset='marketer'))
        self.assertIn('# Ментальность: маркетолог', text)
        self.assertIn('только после «да» владельца продукта', text)
        self.assertIn('skills/anchor/marketing.md', text)

    def test_sales_general_role_written_with_its_limits(self):
        text = self.role(self.topic(mindset='sales'))
        self.assertIn('# Ментальность: продажник', text)
        self.assertIn('только после «да» владельца продукта', text)
        self.assertIn('skills/anchor/sales.md', text)

    def test_no_mindset_field_no_mindset(self):
        self.assertNotIn('Ментальность', self.role(self.topic()))

    def test_project_mindset_wins(self):
        self.override('reviewer', '# Ментальность проекта\n')
        text = self.role(self.topic(mindset='reviewer'))
        self.assertIn('Ментальность проекта', text)
        self.assertNotIn('Ментальность: ревьюер', text)

    def test_unknown_or_bad_mindset_rejected(self):
        for role in ('tester', '../reviewer'):
            with self.assertRaises(Q.Fail):
                Q.mindset_file(self.topic(mindset=role))


class LiveWorker(Base):
    """Ментальность уже запущенному воркеру — без перезапуска темы."""

    def setUp(self):
        super().setUp()
        self.wt = self.root / 'wt'
        git('worktree', 'add', '-q', '-b', 'topic', str(self.wt), cwd=self.repo)
        self.role = self.wt / 'CLAUDE.local.md'
        self.role.write_text('# Ты воркер темы anc-abcd.\n', encoding='utf-8')

    def mindset(self, role):
        with patch('builtins.print'):
            Q.cmd_mindset(role, str(self.wt))
        return self.role.read_text(encoding='utf-8')

    def test_appended_to_role_file_keeping_the_role(self):
        text = self.mindset('reviewer')
        self.assertIn('Ты воркер темы anc-abcd', text)
        self.assertIn('# Ментальность: ревьюер', text)

    def test_second_call_replaces_not_duplicates(self):
        self.mindset('reviewer')
        self.override('reviewer', '# Ментальность проекта\n')
        text = self.mindset('reviewer')
        self.assertEqual(text.count(Q.MIND_START), 1)
        self.assertIn('Ментальность проекта', text)
        self.assertNotIn('Ментальность: ревьюер', text)

    def test_tree_without_role_file_rejected(self):
        self.role.unlink()
        with self.assertRaises(Q.Fail):
            self.mindset('reviewer')


if __name__ == '__main__':
    unittest.main()
