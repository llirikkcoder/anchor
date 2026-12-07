"""Contracts for connected settings, precedence, private inventory and delivery."""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch

SCRIPTS=Path(__file__).resolve().parents[1]/'scripts'
sys.path.insert(0,str(SCRIPTS))
import anchor_settings as cfg


def load_script(name):
    loader=importlib.machinery.SourceFileLoader('test_'+name.replace('-','_'),str(SCRIPTS/name))
    spec=importlib.util.spec_from_loader(loader.name,loader)
    module=importlib.util.module_from_spec(spec);sys.modules[loader.name]=module
    loader.exec_module(module)
    return module


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.home=self.root/'home';self.repo=self.root/'repo'
        self.home.mkdir();self.repo.mkdir();(self.repo/'.git').mkdir()
        env={k:v for k,v in os.environ.items() if not k.startswith('ANCHOR_')}
        env['HOME']=str(self.home)
        self.environment=patch.dict(os.environ,env,clear=True);self.environment.start();self.addCleanup(self.environment.stop)
        cfg._read.cache_clear()
        self.settings=cfg.Settings(self.repo,self.home)

    def write(self,path,text):
        path.parent.mkdir(parents=True,exist_ok=True);path.write_text(text)

    def cli(self,*args,ok=True):
        r=subprocess.run([sys.executable,str(SCRIPTS/'anchor-settings'),*args,'--project',str(self.repo)],capture_output=True,text=True)
        if ok:self.assertEqual(r.returncode,0,r.stderr)
        return r

    def test_precedence_and_empty_environment_override(self):
        self.assertEqual(self.settings.get('worker_model','sonnet'),'sonnet')
        self.write(self.home/'.anchor/settings','[anchor]\nworker_model="opus"\nmax_workers=2\n')
        self.assertEqual(cfg.getenv('ANCHOR_WORKER_MODEL','sonnet',project=self.repo),'opus')
        self.write(self.repo/'.anchor/settings','[anchor]\nworker_model="haiku"\nmax_workers=4\n')
        self.assertEqual(self.settings.lookup('worker_model','sonnet'),('haiku','project'))
        os.environ['ANCHOR_WORKER_MODEL']=''
        os.environ['ANCHOR_MAX']='7'
        self.assertEqual(cfg.getenv('ANCHOR_WORKER_MODEL','sonnet',project=self.repo),'')
        self.assertEqual(self.settings.get('max_workers','3'),7)

    def test_atomic_set_validates_every_assignment_and_preserves_other_sections(self):
        path=self.repo/'.anchor/settings'
        self.write(path,'[other]\nowner="keep"\n\n[anchor]\nworker_model="sonnet"\n')
        before=path.read_bytes()
        with self.assertRaises(cfg.SettingsError):
            self.settings.set({'worker_model':'opus','max_workers':0})
        self.assertEqual(path.read_bytes(),before)
        self.settings.set({'ANCHOR_MAX':4,'close_confirm':'ask'})
        self.settings.set({'telegram_escalation':False})
        document=tomllib.loads(path.read_text())
        self.assertEqual(document['other'],{'owner':'keep'})
        self.assertEqual(document['anchor']['max_workers'],4)
        self.assertEqual(document['anchor']['worker_model'],'sonnet')
        self.assertFalse(document['anchor']['telegram_escalation'])
        self.assertEqual(path.stat().st_mode & 0o777,0o600)

    def test_context_and_unconnected_candidates_cannot_be_saved(self):
        for key in ('ANCHOR_PARENT','kind','branch_tail','heavy_slots','preflight_gates','invented'):
            with self.subTest(key=key),self.assertRaises(cfg.SettingsError):
                self.settings.set({key:'anything'})
        self.assertFalse((self.repo/'.anchor/settings').exists())

    def test_global_set_and_project_without_git(self):
        self.settings.set({'max_workers':2},scope='global')
        self.assertFalse((self.repo/'.anchor/settings').exists())
        self.assertEqual(cfg.Settings(self.root,self.home).get('max_workers','3'),2)
        with self.assertRaises(cfg.SettingsError):cfg.Settings(self.root,self.home).set({'max_workers':3})

    def test_invalid_toml_error_does_not_echo_values(self):
        self.write(self.repo/'.anchor/settings','[anchor]\nworker_model="HIDDEN_SECRET\n')
        r=self.cli('--json',ok=False)
        self.assertNotEqual(r.returncode,0)
        self.assertNotIn('HIDDEN_SECRET',r.stdout+r.stderr)
        self.assertNotIn('Traceback',r.stderr)

    def test_unknown_file_key_fails_instead_of_becoming_a_noop(self):
        self.write(self.repo/'.anchor/settings','[anchor]\npretend=true\n')
        r=self.cli('--json',ok=False)
        self.assertNotEqual(r.returncode,0)
        self.assertIn('неподключённый ключ',r.stderr)

    def test_cli_set_reports_when_environment_wins(self):
        os.environ['ANCHOR_MAX']='6'
        result=json.loads(self.cli('set','max_workers=2').stdout)
        self.assertEqual(result['environment_overrides'],['max_workers'])
        self.assertEqual(self.cli('get','max_workers').stdout.strip(),'6')
        del os.environ['ANCHOR_MAX']
        self.assertEqual(self.cli('get','max_workers').stdout.strip(),'2')

    def test_options_can_precede_assignments_and_invalid_modes_are_rejected(self):
        self.cli('set','--scope','global','close_confirm=ask')
        self.assertEqual(self.cli('get','close_confirm').stdout.strip(),'ask')
        for assignment in ('bash_pitfalls=typo','no_mr=typo','ticket_re=['):
            with self.subTest(assignment=assignment):
                self.assertNotEqual(self.cli('set',assignment,ok=False).returncode,0)

    def test_only_connected_policy_keys_are_in_the_dialog(self):
        report=json.loads(self.cli('--json').stdout)
        interactive={r['key'] for r in report['settings'] if r['interactive']}
        self.assertEqual(interactive,set(cfg.INTERACTIVE))
        self.assertEqual(len(interactive),12)
        for row in report['settings']:
            self.assertTrue(row['readers'],row['key'])
        self.assertEqual({r['env'] for r in report['settings'] if r['readonly']},cfg.READ_ONLY)
        for key in cfg.POLICIES:
            spec=cfg.discover()[key]
            self.assertTrue(any(r.startswith('skills/anchor/') for r in spec.readers),key)
        self.assertFalse(any(r['different_from_default'] for r in report['settings']))

    def test_discovery_reads_new_variables_without_executing_sources(self):
        tree=self.root/'discovery';(tree/'scripts').mkdir(parents=True);(tree/'hooks').mkdir()
        self.write(tree/'scripts/future','import os\nDEFAULT="future"\nvalue=os.environ.get("ANCHOR_FUTURE",DEFAULT)\nraise RuntimeError("do not execute")\n')
        self.write(tree/'hooks/embedded.sh',"#!/bin/sh\npython3 - <<'PY'\nimport os\nx=os.environ.get('ANCHOR_EMBEDDED','yes')\nPY\ny=${ANCHOR_SHELL:-fallback}\n")
        found=cfg.discover(tree)
        self.assertEqual(found['future'].default,'future')
        self.assertTrue(found['future'].readonly)  # Listing a raw env read must not promise file support.
        self.assertEqual(found['embedded'].default,'yes')
        self.assertEqual(found['shell'].default,'fallback')
        self.assertTrue(found['future'].readers[0].startswith('scripts/future:'))

    def test_empty_shell_path_environment_uses_caller_fallback(self):
        self.write(self.repo/'.anchor/settings','[anchor]\nmetrics_file="file-value"\n')
        os.environ['ANCHOR_METRICS_FILE']=''
        value=self.cli('--env','ANCHOR_METRICS_FILE','--default','fallback').stdout.strip()
        self.assertEqual(value,'fallback')

    def test_secrets_are_masked_in_json_and_text_including_embedded_values(self):
        cli=load_script('anchor-settings')
        secret='hidden-credential-785'
        os.environ['ANCHOR_TEST_TOKEN']=secret
        specs={
            'test_token':cfg.Spec('test_token','ANCHOR_TEST_TOKEN',secret,'Secret',readers=['scripts/future:1'],
                defaults=[{'reader':'scripts/future:1','value':secret,'expression':repr(secret)}]),
            'ordinary':cfg.Spec('ordinary','ANCHOR_ORDINARY','command '+secret,'Command',readers=['scripts/future:2']),
        }
        with patch.object(cli,'discover',return_value=specs):report=cli.overview(self.settings)
        self.assertEqual(report['settings'][1]['environment'],'***')
        self.assertNotIn(secret,json.dumps(report))
        output=io.StringIO()
        with contextlib.redirect_stdout(output):cli.show_table(report)
        self.assertNotIn(secret,output.getvalue())

    def test_inventory_is_read_only_and_does_not_read_prompt_or_token_bodies(self):
        self.write(self.home/'.anchor/prompts/task.md','DO_NOT_PRINT_PROMPT_BODY')
        self.write(self.home/'.anchor/queue/pending/topic.json','DO_NOT_PRINT_QUEUE_BODY')
        self.write(self.home/'.anchor/queue/run.lock','not a topic')
        self.write(self.home/'.anchor/metrics.jsonl','PRIVATE_METRICS_BODY')
        self.write(self.home/'.anchor/deploy_allow','api\nworker # note\nBAD=SECRET\n')
        self.write(self.repo/'.anchor/gates','[gates]\nlint = make lint\n[risk]\ndeploy/\n[env]\nPASSWORD=DO_NOT_PRINT_TOKEN\n')
        self.write(self.home/'.claude/plugins/marketplaces/anchor/.claude-plugin/plugin.json','{"version":"9.0"}')
        def snapshot():
            return {str(p):p.read_bytes() for root in (self.repo,self.home) for p in root.rglob('*') if p.is_file()}
        before=snapshot()
        report=json.loads(self.cli('--json').stdout)
        self.assertEqual(snapshot(),before)
        self.assertEqual(report['anchor_home']['deploy_allow']['services'],['api','worker'])
        self.assertEqual(report['anchor_home']['queue']['count'],1)
        self.assertEqual(report['anchor_home']['queue']['recent'],['pending/topic.json'])
        self.assertEqual(report['project_gates']['risk'],['deploy/'])
        self.assertEqual(report['versions']['marketplace']['plugin_version'],'9.0')
        text=json.dumps(report)
        for secret in ('DO_NOT_PRINT_PROMPT_BODY','DO_NOT_PRINT_QUEUE_BODY','PRIVATE_METRICS_BODY','DO_NOT_PRINT_TOKEN','BAD=SECRET'):
            self.assertNotIn(secret,text)

    def test_file_settings_reach_queue_state_metrics_and_frozen_guard(self):
        self.write(self.home/'.anchor/settings','[anchor]\nmax_workers=2\nqueue_poll_seconds=17\nstale_minutes=9\nguard="/configured/guard"\n')
        before=Path.cwd()
        try:
            os.chdir(self.repo)
            queue=load_script('anchor-queue');state=load_script('worker-state')
        finally:os.chdir(before)
        self.assertEqual((queue.MAX,queue.POLL,state.STALE_MIN),(2,17,9))
        self.assertEqual(queue.worker_env({'trees':[{'repo':str(self.repo)}],'orchestrator':'parent'})['ANCHOR_GUARD'],'/configured/guard')
        self.assertNotIn('Миграцию применяешь сам',queue.prompt_text({'orchestrator':'parent','prompt':'task'},str(self.repo)))

    def test_disabled_telegram_exits_before_looking_for_token_or_network(self):
        self.write(self.home/'.anchor/settings','[anchor]\ntelegram_escalation=false\n')
        r=subprocess.run([sys.executable,str(SCRIPTS/'anchor-tg-send')],cwd=self.repo,input='test',capture_output=True,text=True)
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertIn('выключена',r.stdout)


class DeliveryPolicyTests(unittest.TestCase):
    def test_never_pushes_and_records_without_invoking_gh(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);repo=root/'repo';repo.mkdir();home=root/'home';home.mkdir();bins=root/'bin';bins.mkdir()
            env={k:v for k,v in os.environ.items() if not k.startswith('ANCHOR_')}
            env.update(HOME=str(home),PATH=str(bins)+os.pathsep+env['PATH'])
            def run(*cmd):
                p=subprocess.run(cmd,cwd=repo,env=env,capture_output=True,text=True)
                self.assertEqual(p.returncode,0,p.stdout+p.stderr);return p.stdout
            run('git','init','-b','main');run('git','config','user.name','Settings Test');run('git','config','user.email','test@example.invalid')
            (repo/'base').write_text('base');run('git','add','.');run('git','commit','-qm','base')
            remote=root/'remote.git';run('git','init','--bare',str(remote));run('git','remote','add','origin',str(remote));run('git','push','-u','origin','main')
            run('git','checkout','-b','feat/settings-123')
            (repo/'.anchor').mkdir()
            metrics=root/'file-configured-metrics.jsonl'
            (repo/'.anchor/settings').write_text('[anchor]\nreview_request_policy="never"\nmetrics_file='+json.dumps(str(metrics))+'\n')
            (repo/'feature.txt').write_text('feature');run('git','add','.');run('git','commit','-qm','feature')
            gh=bins/'gh';gh.write_text('#!/bin/sh\necho CALLED >&2\nexit 99\n');gh.chmod(0o755)
            bd=bins/'bd';bd.write_text('#!/usr/bin/env python3\nimport sys,json\nif sys.argv[1]=="show":print(json.dumps({"title":"Settings test"}))\n');bd.chmod(0o755)
            good_settings=(repo/'.anchor/settings').read_text()
            (repo/'.anchor/settings').write_text('[anchor]\nreview_request_policy="typo"\n')
            run('git','add','.');run('git','commit','-qm','invalid settings')
            failed=subprocess.run([str(SCRIPTS/'worker-done'),'done','--anchor','settings-123'],cwd=repo,env=env,capture_output=True,text=True)
            self.assertNotEqual(failed.returncode,0)
            self.assertEqual(run('git','ls-remote','origin','refs/heads/feat/settings-123'),'')
            self.assertFalse((repo/'.anchor/done.json').exists())
            self.assertFalse(metrics.exists())
            (repo/'.anchor/settings').write_text(good_settings)
            run('git','add','.');run('git','commit','-qm','fix settings')
            out=run(str(SCRIPTS/'worker-done'),'done','--anchor','settings-123')
            marker=json.loads((repo/'.anchor/done.json').read_text())
            self.assertEqual(marker['status'],'done');self.assertEqual(marker['prs'],[])
            self.assertEqual(json.loads(metrics.read_text())['prs'],[])
            self.assertNotIn('CALLED',out)
            self.assertIn('refs/heads/feat/settings-123',run('git','ls-remote','origin','refs/heads/feat/settings-123'))


if __name__=='__main__':unittest.main()
