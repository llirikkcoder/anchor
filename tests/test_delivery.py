"""Delivery regression checks; all remotes and beads live in a temporary directory."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.env = dict(os.environ, PATH=f'{self.bin}:{os.environ["PATH"]}',
                        ANCHOR_METRICS_FILE=str(self.root / 'metrics.jsonl'),
                        ANCHOR_HEAVY='/nonexistent', TEST_DATA=str(self.root))
        self.stub('bd', '''import json, os, pathlib, sys
root = pathlib.Path(os.environ['TEST_DATA'])
p = root / 'beads.json'
d = json.loads(p.read_text()) if p.exists() else {'comments': [], 'labels': []}
a = sys.argv[1:]
if a[0] == 'show': print(json.dumps({'title': 'Delivery', 'status': 'open', 'labels': d['labels']}))
elif a[:2] == ['comments', 'add']: d['comments'].append({'text': a[3]})
elif a[0] == 'comments': print(json.dumps(d['comments']))
elif a[:2] == ['label', 'add']: d['labels'].append(a[3])
elif a[:2] == ['provenance', 'record']: d.setdefault('prov', []).append(a[2:])
else: sys.exit('unexpected bd arguments: ' + repr(a))
p.write_text(json.dumps(d))
''')
        self.stub('gh', '''import json, os, pathlib, sys
root = pathlib.Path(os.environ['TEST_DATA'])
with (root / 'gh.log').open('a') as f: f.write(json.dumps(sys.argv[1:]) + '\\n')
if 'github.com' not in os.environ.get('TEST_ORIGIN', ''): sys.exit(99)
url = 'https://github.com/owner/repo/pull/7'
if sys.argv[1:3] == ['pr', 'list'] and os.environ.get('GH_MERGED') and 'merged' in sys.argv: print(url)
elif sys.argv[1:3] == ['pr', 'create']: print(url)
elif sys.argv[1:3] == ['pr', 'view']:
 print(json.dumps({'state': 'MERGED' if os.environ.get('GH_MERGED') else 'OPEN', 'mergedAt': '2026-12-06T12:00:00Z', 'mergeCommit': {'oid': 'abcdef0123456789'}}) if 'state,mergedAt,mergeCommit' in sys.argv else url)
''')
        self.remote = self.root / 'remote.git'
        self.tree = self.root / 'tree'
        self.run_cmd('git', 'init', '--bare', str(self.remote))
        self.run_cmd('git', 'init', '-b', 'main', str(self.tree))
        self.git('config', 'user.name', 'Delivery Test')
        self.git('config', 'user.email', 'delivery@example.invalid')
        (self.tree / 'base.txt').write_text('base')
        self.commit('base')
        self.git('remote', 'add', 'origin', str(self.remote))
        self.git('push', '-u', 'origin', 'main')
        self.git('checkout', '-b', 'feat/test-123')
        (self.tree / 'deploy').mkdir()
        (self.tree / 'deploy/service').write_text('new')
        (self.tree / '.anchor').mkdir()
        (self.tree / '.anchor/gates').write_text('[gates]\nunit = test -f deploy/service\n[risk]\ndeploy/\n')
        self.commit('feature')
        self.head = self.git('rev-parse', 'HEAD').strip()

    def stub(self, name, code):
        p = self.bin / name
        p.write_text('#!/usr/bin/env python3\n' + code)
        p.chmod(0o755)

    def run_cmd(self, *cmd, ok=True):
        r = subprocess.run(cmd, env=self.env, capture_output=True, text=True)
        if ok:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def git(self, *args):
        return self.run_cmd('git', '-C', str(self.tree), *args).stdout

    def commit(self, title):
        self.git('add', '.')
        self.git('commit', '-qm', title)

    def origin(self, url):
        self.git('config', f'url.{self.remote}.insteadOf', url)
        self.git('remote', 'set-url', 'origin', url)
        self.env['TEST_ORIGIN'] = url

    def done(self, *args, ok=True):
        return self.run_cmd(str(SCRIPTS / 'worker-done'), '--tree', str(self.tree),
                            '--anchor', 'test-123', 'Изменено; не проверено: OQ', *args, ok=ok)

    def trace(self, *args, ok=True):
        return self.run_cmd(str(SCRIPTS / 'merge-trace'), *args, ok=ok)

    def marker(self):
        return json.loads((self.tree / '.anchor/done.json').read_text())

    def beads(self):
        return json.loads((self.root / 'beads.json').read_text())

    def test_gitlab_push_gates_risk_marker_and_telemetry_without_gh(self):
        self.origin('git@gitlab.example:group/subgroup/repo.git')
        self.done()
        marker = self.marker()
        self.assertEqual(marker['prs'], [])
        self.assertEqual(marker['local_heads'], [self.head])
        self.assertEqual((marker['gates'], marker['risk'], marker['status']), ('passed', 'high', 'done'))
        self.assertEqual(self.git('rev-parse', 'origin/feat/test-123').strip(), self.head)
        self.assertEqual(self.git('rev-parse', 'origin/main').strip(), self.git('rev-parse', 'HEAD^').strip())
        metrics = json.loads((self.root / 'metrics.jsonl').read_text())
        self.assertEqual((metrics['gates'], metrics['risk'], metrics['prs']), ('passed', 'high', []))
        self.assertIn('СДЕЛАНО:', self.beads()['comments'][0]['text'])
        self.assertFalse((self.root / 'gh.log').exists())

    def specs(self, check_b):
        (self.tree / '.anchor/specs.md').write_text(
            '# Спецификация: доставка\n'
            '## сервис выкладывается\nДано: ветка темы\nКогда: worker-done\n'
            'Тогда: файл сервиса на месте\nПроверка: test -f deploy/service\n'
            f'## второй сценарий\nКогда: проверка\nТогда: итог\nПроверка: {check_b}\n')
        self.commit('specs')

    def test_red_specs_block_done_before_push(self):
        self.origin('git@gitlab.example:group/repo.git')
        self.specs('false')
        r = self.done(ok=False)
        self.assertIn('не все сценарии зелёные', r.stderr)
        self.assertIn('✗ второй сценарий', r.stderr)
        self.assertFalse((self.tree / '.anchor/done.json').exists())
        self.assertNotIn('feat/test-123', self.run_cmd('git', '--git-dir', str(self.remote), 'branch').stdout)

    def test_not_done_reports_specs_progress(self):
        self.origin('git@gitlab.example:group/repo.git')
        self.specs('false')
        self.done('--not-done')
        self.assertEqual(self.marker()['specs'], {'passed': 1, 'total': 2, 'removed': []})
        self.assertIn('Сценарии: 1/2 зелёных', self.beads()['comments'][0]['text'])

    def test_green_specs_why_history_format_and_provenance(self):
        self.origin('git@gitlab.example:group/repo.git')
        self.specs('true')
        self.done('--why', 'гейт вместо метки: bd ready его видит')
        first = self.marker()
        self.assertEqual((first['format'], first['specs']['passed'], first['why']),
                         (1, 2, 'гейт вместо метки: bd ready его видит'))
        text = self.beads()['comments'][0]['text']
        self.assertIn('Почему: гейт вместо метки', text)
        self.assertIn('✓ сервис выкладывается', text)
        prov = self.beads()['prov']
        self.assertIn(['--issue', 'test-123', '--kind', 'commit', '--source', 'worker-done',
                       '--ref', self.git('rev-parse', 'HEAD').strip(), '--ref-kind', 'git-sha'],
                      [p[:10] for p in prov])
        self.done('--not-done')  # второй круг: прежний маркер — в историю
        hist = (self.tree / '.anchor/done.history.jsonl').read_text().splitlines()
        self.assertEqual(len(hist), 1)
        self.assertEqual(json.loads(hist[0])['status'], 'done')
        self.assertEqual(self.marker()['status'], 'not_done')

    def test_non_github_https_and_ssh_urls_skip_gh(self):
        for url in ('https://github.com.evil.invalid/a/b.git', 'ssh://git@gitlab.example:2222/a/b.git'):
            with self.subTest(url=url):
                self.origin(url)
                self.done('--skip-gates')
                self.assertEqual(self.marker()['local_heads'], [self.head])
                self.assertFalse((self.root / 'gh.log').exists())

    def test_gitlab_not_done_still_pushes_and_marks_without_mr(self):
        self.origin('https://gitlab.example/group/repo.git')
        self.done('--not-done')
        self.assertEqual((self.marker()['status'], self.marker()['gates']), ('not_done', 'none'))
        self.assertFalse((self.root / 'gh.log').exists())

    def test_github_still_creates_pr_and_sweeps_it(self):
        self.origin('https://github.com/owner/repo.git')
        self.done()
        self.assertEqual(self.marker()['prs'], ['https://github.com/owner/repo/pull/7'])
        self.assertNotIn('local_heads', self.marker())
        calls = [json.loads(x) for x in (self.root / 'gh.log').read_text().splitlines()]
        self.assertTrue(any(c[:2] == ['pr', 'create'] for c in calls))
        self.assertTrue(any('state,mergedAt,mergeCommit' in c for c in calls))

    def test_github_merged_pr_is_traced_without_creating_duplicate(self):
        self.origin('git@github.com:owner/repo.git')
        self.env['GH_MERGED'] = '1'
        self.done()
        self.assertEqual(self.marker()['prs'], ['https://github.com/owner/repo/pull/7 (уже слит)'])
        calls = [json.loads(x) for x in (self.root / 'gh.log').read_text().splitlines()]
        self.assertFalse(any(c[:2] == ['pr', 'create'] for c in calls))
        self.assertIn('PR #7 слит abcdef0 2026-12-06', self.beads()['comments'][-1]['text'])
        self.assertEqual(self.beads()['labels'], ['pr-merged'])

    def test_custom_base_is_saved_and_used_by_sweep(self):
        self.origin('https://gitlab.example/group/repo.git')
        self.git('branch', 'release', 'origin/main')
        self.git('push', 'origin', 'release')
        self.done('--base', 'release')
        self.assertEqual(self.marker()['base'], 'release')
        self.git('checkout', 'release')
        self.git('merge', '--no-ff', 'feat/test-123', '-m', 'Merge release')
        self.git('push', 'origin', 'release')
        self.trace('--sweep', str(self.tree))
        self.assertIn('origin/release', self.beads()['comments'][-1]['text'])

    def test_nested_merges_use_first_integration_on_main(self):
        self.git('checkout', '-b', 'staging', 'main')
        self.git('merge', '--no-ff', 'feat/test-123', '-m', 'Inner merge')
        self.git('checkout', 'main')
        self.git('merge', '--no-ff', 'staging', '-m', 'Merge staging')
        first = self.git('rev-parse', 'HEAD').strip()
        self.git('checkout', '-b', 'second')
        (self.tree / 'second.txt').write_text('second')
        self.commit('second')
        self.git('checkout', 'main')
        self.git('merge', '--no-ff', 'second', '-m', 'Later merge')
        self.git('push', 'origin', 'main')
        self.trace('test-123', '--local', str(self.tree), self.head)
        self.assertIn('слит ' + first[:7], self.beads()['comments'][-1]['text'])

    def test_squash_is_not_a_local_merge_trace(self):
        self.git('checkout', 'main')
        self.git('merge', '--squash', 'feat/test-123')
        self.git('commit', '-qm', 'Squash feature')
        self.git('push', 'origin', 'main')
        r = self.trace('test-123', '--local', str(self.tree), self.head)
        self.assertIn('следа нет', r.stdout)
        self.assertFalse((self.root / 'beads.json').exists())

    def test_failed_gate_prevents_push_and_marker(self):
        self.origin('https://gitlab.example/group/repo.git')
        (self.tree / '.anchor/gates').write_text('[gates]\nunit = echo broken >&2; exit 1\n')
        self.commit('failing gate')
        r = self.done(ok=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('EXPECTED:', r.stderr)
        self.assertIn('SAW:', r.stderr)
        self.assertFalse((self.tree / '.anchor/done.json').exists())
        self.assertEqual(self.git('ls-remote', 'origin', 'refs/heads/feat/test-123'), '')

    def test_local_merge_requires_push_and_sweep_is_idempotent(self):
        self.origin('ssh://git@gitlab.example:2222/group/repo.git')
        self.done()
        self.git('checkout', 'main')
        self.git('merge', '--no-ff', 'feat/test-123', '-m', 'Merge feature')
        merge = self.git('rev-parse', 'HEAD').strip()
        r = self.trace('test-123', '--local', str(self.tree), self.head)
        self.assertIn('следа нет', r.stdout)
        self.assertEqual(len(self.beads()['comments']), 1)
        self.git('push', 'origin', 'main')
        self.trace('--sweep', str(self.tree), '--dry-run')
        self.assertEqual(len(self.beads()['comments']), 1)
        # A moving branch must not change the delivered SHA in the marker.
        self.git('checkout', 'feat/test-123')
        (self.tree / 'later.txt').write_text('later')
        self.commit('later feature work')
        self.trace('--sweep', str(self.tree))
        self.trace('--sweep', str(self.tree))
        comments = self.beads()['comments']
        self.assertEqual(len(comments), 2)
        self.assertIn(merge[:7], comments[-1]['text'])
        self.assertIn('осталось: OQ', comments[-1]['text'])
        self.assertEqual(self.beads()['labels'], ['pr-merged'])
        self.assertFalse((self.root / 'gh.log').exists())

    def test_fast_forward_and_shared_ancestor_do_not_count_as_merge(self):
        self.git('checkout', 'main')
        self.git('merge', '--ff-only', 'feat/test-123')
        self.git('push', 'origin', 'main')
        r = self.trace('test-123', '--local', str(self.tree), self.head)
        self.assertIn('следа нет', r.stdout)
        self.git('checkout', '-b', 'second')
        (self.tree / 'second.txt').write_text('second')
        self.commit('second')
        self.git('checkout', 'main')
        self.git('merge', '--no-ff', 'second', '-m', 'Merge second')
        self.git('push', 'origin', 'main')
        r = self.trace('test-123', '--local', str(self.tree), self.head)
        self.assertIn('следа нет', r.stdout)
        self.assertFalse((self.root / 'beads.json').exists())

    def test_failed_fetch_does_not_record_local_merge(self):
        self.git('remote', 'set-url', 'origin', str(self.root / 'missing.git'))
        r = self.trace('test-123', '--local', str(self.tree), self.head, ok=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse((self.root / 'beads.json').exists())


if __name__ == '__main__':
    unittest.main()
