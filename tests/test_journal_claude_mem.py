"""Кандидаты в журнал решений из claude-mem: синтетическая SQLite-база, реальная не читается."""
import importlib.machinery
import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'decision-journal-collect'


def load():
    loader = importlib.machinery.SourceFileLoader('t_journal_collect', str(SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


J = load()
LO = datetime(2026, 12, 8, tzinfo=timezone.utc)
HI = datetime(2026, 12, 9, tzinfo=timezone.utc)


class ClaudeMemCandidates(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root / 'mem.db'
        self.settings = self.root / 'settings.json'
        self.settings.write_text(json.dumps(
            {'CLAUDE_MEM_EXCLUDED_PROJECTS': 'secret-proj,**/secret-proj/**'}))
        self.tree = self.root / 'wt' / 'topic-tree'
        self.tree.mkdir(parents=True)
        (self.tree / 'CLAUDE.local.md').write_text('# Ты воркер темы proj-a1b2. Оркестратор — агент herdr «o».\n')
        con = sqlite3.connect(self.db)
        con.executescript('''
            CREATE TABLE sdk_sessions (id INTEGER PRIMARY KEY, content_session_id TEXT, memory_session_id TEXT,
                                       project TEXT, cwd TEXT);
            CREATE TABLE observations (id INTEGER PRIMARY KEY, memory_session_id TEXT, project TEXT, type TEXT,
                                       title TEXT, narrative TEXT, prompt_number INTEGER, created_at TEXT);
            CREATE TABLE user_prompts (id INTEGER PRIMARY KEY, session_db_id INTEGER, content_session_id TEXT,
                                       prompt_number INTEGER, prompt_text TEXT, created_at TEXT);
        ''')
        self.con = con
        self.addCleanup(con.close)
        self.session(1, 'llirikkcoder/anchor', str(self.tree))
        self.session(2, 'llirikkcoder/anchor', str(self.root / 'x' / 'secret-proj' / 'wt'))
        self.session(3, 'other/repo', '/tmp/other')

    def session(self, sid, project, cwd):
        self.con.execute('INSERT INTO sdk_sessions VALUES (?,?,?,?,?)', (sid, f'cs{sid}', f'ms{sid}', project, cwd))

    def obs(self, oid, sid, pn, type_='decision', title='Model paraphrase of a decision', at='2026-12-08T10:00:00.000Z'):
        self.con.execute('INSERT INTO observations VALUES (?,?,?,?,?,?,?,?)',
                         (oid, f'ms{sid}', 'p', type_, title, 'English narrative', pn, at))

    def prompt(self, sid, pn, text, at='2026-12-08T09:59:00.000Z'):
        self.con.execute('INSERT INTO user_prompts (session_db_id, content_session_id, prompt_number, prompt_text, created_at)'
                         ' VALUES (?,?,?,?,?)', (sid, f'cs{sid}', pn, text, at))

    def collect(self, **kw):
        self.con.commit()
        return J.from_claude_mem(LO, HI, str(self.db), settings_path=str(self.settings), **kw)

    def test_text_is_verbatim_human_prompt_not_paraphrase(self):
        self.prompt(1, 4, 'встраивать — да')
        self.obs(10, 1, 4)
        self.obs(11, 1, 4, title='Second observation of the same reply')
        (c,), _ = self.collect()
        self.assertEqual(c['data']['text'], 'встраивать — да')
        self.assertNotIn('paraphrase', json.dumps(c['data']))
        self.assertEqual(c['data']['ts'], '2026-12-08T09:59:00Z')
        self.assertEqual(c['data']['topic'], 'proj-a1b2')
        self.assertEqual(c['data']['project'], 'anchor')
        self.assertEqual(c['data']['where'], 'окно воркера (дерево topic-tree)')
        self.assertEqual(len(c['check']['context']), 2)  # два наблюдения одной реплики — один кандидат
        self.assertEqual(c['id'], J.rid('d', 'cmem', 'cs1', 4))

    def test_orchestrator_and_service_prompts_are_not_candidates(self):
        for pn, text in enumerate(['От оркестратора w2:p7. сделай', 'Оркестратор w2:p7: PR слит',
                                   'ЗАПРОС rq-261208-170730-c050 ОТКЛОНЁН (w2:p7): …',
                                   '<pasted_content id="1">текст</pasted_content>',
                                   '<task-notification>done</task-notification>'], 1):
            self.prompt(1, pn, text)
            self.obs(pn, 1, pn)
        cands, skipped = self.collect()
        self.assertEqual(cands, [])
        self.assertEqual(skipped['не реплика человека'], 5)

    def test_excluded_path_other_project_and_non_decision_are_skipped(self):
        self.prompt(2, 1, 'секретное решение')
        self.obs(1, 2, 1)
        self.prompt(3, 1, 'чужой проект')
        self.obs(2, 3, 1)
        self.prompt(1, 2, 'просто находка')
        self.obs(3, 1, 2, type_='discovery')
        cands, skipped = self.collect()
        self.assertEqual(cands, [])
        self.assertEqual(skipped['исключённый проект'], 1)

    def test_out_of_period_skipped(self):
        self.prompt(1, 1, 'вчерашнее', at='2026-12-07T10:00:00.000Z')
        self.obs(1, 1, 1, at='2026-12-07T10:01:00.000Z')
        cands, skipped = self.collect()
        self.assertEqual((cands, skipped['вне периода']), ([], 1))

    def test_missing_prompt_gives_empty_text_never_paraphrase(self):
        self.obs(1, 1, 7)
        (c,), _ = self.collect()
        self.assertEqual((c['data']['text'], c['data']['ts']), ('', ''))
        self.assertIn('не найдена', c['check']['note'])

    def test_secrets_scrubbed(self):
        self.prompt(1, 1, 'да, token=abcdef1234567890 и в бой')
        self.obs(1, 1, 1)
        (c,), _ = self.collect()
        self.assertNotIn('abcdef1234567890', c['data']['text'])

    def test_cli_writes_candidates_apart_from_batches_and_marks_them(self):
        self.prompt(1, 1, 'сливаем')
        self.obs(1, 1, 1)
        self.con.commit()
        out = self.root / 'jo'
        env = {'HOME': str(self.root), 'PATH': '/usr/bin:/bin'}
        # HOME подменён: seen.json и settings.json claude-mem — во временном каталоге
        r = subprocess.run([sys.executable, str(SCRIPT), '--since', '2026-12-08', '--until', '2026-12-09',
                            '--no-eva', '--no-lanes', '--claude-mem-db', str(self.db), '--out', str(out)],
                           capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('кандидатов 1', r.stdout)
        self.assertEqual(list(out.glob('batch-*.json')), [])
        (c,) = json.loads((out / 'candidates.json').read_text())
        r = subprocess.run([sys.executable, str(SCRIPT), 'mark-candidates', str(out), c['id']],
                           capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        seen = json.loads((self.root / '.anchor' / 'decision-journal' / 'seen.json').read_text())
        self.assertIn(f"decisions/{c['id']}", seen)
        r = subprocess.run([sys.executable, str(SCRIPT), '--since', '2026-12-08', '--until', '2026-12-09',
                            '--no-eva', '--no-lanes', '--claude-mem-db', str(self.db), '--out', str(out)],
                           capture_output=True, text=True, env=env)
        self.assertIn('кандидатов 0 (уже разобрано 1', r.stdout)


if __name__ == '__main__':
    unittest.main()
