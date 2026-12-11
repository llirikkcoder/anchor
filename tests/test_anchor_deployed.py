"""anchor-deployed: коды тикетов между тегами и живая панель воркера каждого. Данные синтетические."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'anchor-deployed'


class Deployed(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / 'repo'
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        git = lambda *a: subprocess.run(['git', '-C', str(self.repo), *a], check=True, capture_output=True)
        subprocess.run(['git', 'init', '-q', '-b', 'main', str(self.repo)], check=True)
        git('config', 'user.name', 't')
        git('config', 'user.email', 't@example.invalid')
        git('commit', '-q', '--allow-empty', '-m', 'base')
        git('tag', 'v1')
        for msg in ('TST-1: правка', 'TST-22: другая', 'Merge TST-22: слияние', 'чистка без кода'):
            git('commit', '-q', '--allow-empty', '-m', msg)
        git('tag', 'v2')

    def run_deployed(self, herdr_body):
        (self.bin / 'herdr').write_text('#!/bin/sh\n' + herdr_body)
        (self.bin / 'herdr').chmod(0o755)
        env = dict(os.environ, PATH=f'{self.bin}:{os.environ["PATH"]}')
        return subprocess.run([sys.executable, str(SCRIPT), 'v1', 'v2'], cwd=self.repo, env=env,
                              capture_output=True, text=True, timeout=30)

    def test_live_pane_by_tree_or_name(self):
        agents = {'result': {'agents': [
            {'pane_id': 'w1:p1', 'name': 'w-tst1', 'cwd': '/x/wt/other', 'agent_status': 'idle'},
            {'pane_id': 'w2:p1', 'name': 'w-x', 'cwd': '/x/wt/TST-22-feature', 'agent_status': 'done'},
            # TST-221 — другой тикет: «tst22» в нём не должен совпасть
            {'pane_id': 'w3:p1', 'name': 'w-tst221', 'cwd': '/x/wt/TST-221-x', 'agent_status': 'done'},
        ]}}
        out = self.run_deployed("cat <<'EOF'\n" + json.dumps(agents) + "\nEOF\n")
        self.assertEqual(out.returncode, 0, out.stderr)
        rows = {line.split('\t')[0]: line.split('\t') for line in out.stdout.splitlines()}
        self.assertEqual(set(rows), {'TST-1', 'TST-22'})
        self.assertEqual(rows['TST-1'][3], 'w1:p1 w-tst1 (idle)')
        self.assertEqual(rows['TST-22'][1], '1')  # «Merge TST-22» не считается
        self.assertEqual(rows['TST-22'][3], 'w2:p1 w-x (done)')

    def test_no_pane_and_herdr_down(self):
        out = self.run_deployed("echo '{\"result\":{\"agents\":[]}}'\n")
        self.assertIn('панели нет', out.stdout)
        out = self.run_deployed('exit 1\n')
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('панель ?', out.stdout)
        self.assertIn('не проверены', out.stderr)


if __name__ == '__main__':
    unittest.main()
