"""Очередь включает claude-mem в новых деревьях Claude-воркеров; HAQ — выключен всегда."""
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))


def load_queue():
    loader = importlib.machinery.SourceFileLoader('t_anchor_queue_mem', str(SCRIPTS / 'anchor-queue'))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


Q = load_queue()


class ClaudeMemInNewTrees(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.home = self.root / 'home'
        (self.home / '.claude' / 'plugins').mkdir(parents=True)
        patcher = patch.object(Q, 'HOME', str(self.home))
        patcher.start()
        self.addCleanup(patcher.stop)
        env = patch.dict(os.environ, {'ANCHOR_CLAUDE_MEM': ''})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('ANCHOR_CLAUDE_MEM')

    def install(self):
        (self.home / '.claude' / 'plugins' / 'installed_plugins.json').write_text(
            json.dumps({'plugins': {Q.CLAUDE_MEM: [{'scope': 'user'}]}}))

    def plugins(self, tree, repo):
        tree = self.root / tree
        tree.mkdir(parents=True)
        t = {'trees': [{'path': str(tree), 'repo': str(self.root / repo)}], 'orchestrator': 'o'}
        Q.write_settings(t, str(tree))
        return json.loads((tree / '.claude' / 'settings.local.json').read_text())['enabledPlugins']

    def test_enabled_in_new_anchor_tree_when_installed(self):
        self.install()
        p = self.plugins('anchor-wt/topic', 'anchor')
        self.assertIs(p[Q.CLAUDE_MEM], True)
        self.assertIs(p['telegram@claude-plugins-official'], False)  # прежние выключения на месте

    def test_haq_tree_disabled_even_if_installed(self):
        self.install()
        self.assertIs(self.plugins('haq-wt/as-1234', 'x/haq-ai-concept')[Q.CLAUDE_MEM], False)
        self.assertIs(self.plugins('other-wt/t', 'AZ/haq-ai-concept')[Q.CLAUDE_MEM], False)  # дерево вне haq-wt, репо HAQ

    def test_haq_disabled_even_with_switch_off_or_not_installed(self):
        os.environ['ANCHOR_CLAUDE_MEM'] = '0'
        self.assertIs(self.plugins('haq-wt/a', 'haq-ai-concept')[Q.CLAUDE_MEM], False)

    def test_switch_off_leaves_plugin_untouched(self):
        self.install()
        os.environ['ANCHOR_CLAUDE_MEM'] = '0'
        self.assertNotIn(Q.CLAUDE_MEM, self.plugins('anchor-wt/t', 'anchor'))

    def test_not_installed_leaves_plugin_untouched(self):
        self.assertNotIn(Q.CLAUDE_MEM, self.plugins('anchor-wt/t', 'anchor'))

    def test_name_merely_containing_haq_is_not_haq(self):
        self.install()
        self.assertIs(self.plugins('anchor-wt/haq-lessons-0612', 'anchor')[Q.CLAUDE_MEM], True)


if __name__ == '__main__':
    unittest.main()
