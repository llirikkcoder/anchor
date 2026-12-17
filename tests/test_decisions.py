import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

BIN = Path(__file__).resolve().parents[1] / "bin"


class Decisions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.mail = self.root / "mail"
        self.env = dict(os.environ, ANCHOR_MAIL_DIR=str(self.mail), CLAUDE_PROJECT_DIR="")
        self.repo = self.root / "repo"
        self.peer = self.root / "peer"
        subprocess.run(["git", "init", "-q", self.repo], check=True)
        self.git("-c", "user.name=test", "-c", "user.email=test@example.org",
                 "commit", "--allow-empty", "-qm", "init")
        self.git("worktree", "add", "-q", "--detach", self.peer)
        self.args = ["ask", "--ticket", "T", "--key", "api", "--owner", "lead",
                     "--class", "compat", "--title", "Keep?", "--recommendation", "Yes",
                     "--option", "Yes", "--option", "No"]

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.repo, check=True)

    def cli(self, *args, cwd=None, fail=False):
        r = subprocess.run([BIN / "anchor-decisions", *args], cwd=cwd or self.repo,
                           capture_output=True, text=True, env=self.env)
        if fail:
            self.assertNotEqual(r.returncode, 0)
            return
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_fanout_retry_after_read_and_revised_answer(self):
        self.cli(*self.args, "--id", "q")
        self.assertEqual(self.cli(*self.args, cwd=self.peer)["id"], "q")
        self.cli("resolve", "q", "Yes")
        self.cli("sync")
        self.assertFalse(self.mail.exists())
        self.cli("sync", "--deliver")
        self.assertEqual(len(list(self.mail.glob("*/new/*"))), 2)
        subprocess.run([BIN / "anchor-mail", "read"], cwd=self.repo, env=self.env,
                       capture_output=True, check=True)
        # Имитируем сбой после отправки до фиксации sent.
        path = self.repo / ".git/anchor/decisions.json"
        db = json.loads(path.read_text())
        db["q"]["sent"] = []
        path.write_text(json.dumps(db))
        self.cli("sync", "--deliver")
        self.assertEqual(len(list(self.mail.glob("*/new/*"))), 1)
        self.cli("ack", "q", "1", "done")
        self.assertEqual(self.cli("stats")["compat"]["pending_ack"], 1)
        self.cli("ack", "q", "1", "done", cwd=self.peer)
        self.assertEqual(self.cli("attention"), [])
        self.cli("resolve", "q", "No")
        self.cli("ack", "q", "1", "old", fail=True)
        self.assertEqual(self.cli("attention")[0]["ack"], {})
        self.assertEqual(self.cli(*self.args)["answer"], "No")
        other = self.cli(*self.args[:2], "T2", *self.args[3:])
        self.assertEqual((other["status"], other["precedents"]), ("open", ["q"]))

    def test_late_asker_joins_resolved_question(self):
        self.cli(*self.args, "--id", "q")
        self.cli("resolve", "q", "Yes")
        self.cli("sync", "--deliver")
        self.cli("ack", "q", "1", "done")
        late = self.cli(*self.args, "--id", "q", cwd=self.peer)
        self.assertEqual((late["id"], late["answer"], late["revision"]), ("q", "Yes", 1))
        self.assertEqual(self.cli(*self.args, cwd=self.peer)["id"], "q")
        self.assertEqual([q["id"] for q in self.cli("attention")], ["q"])
        self.cli("sync", "--deliver")
        self.assertEqual(len(list(self.mail.glob("*/new/*"))), 2)
        self.cli("ack", "q", "1", "done", cwd=self.peer)
        self.assertEqual(self.cli("attention"), [])

    def test_defer_delegate_dismiss_and_distinct_questions(self):
        self.cli(*self.args, "--id", "a")
        self.cli(*self.args, "--id", "b", "--key", "db", "--blocks", "Z")
        self.assertEqual(self.cli("attention")[0]["id"], "b")
        self.cli("defer", "b", "2099-01-01T00:00:00Z")
        self.assertEqual(len(self.cli("attention")), 1)
        self.cli("delegate", "a", "architect")
        self.assertEqual(self.cli("attention")[0]["owner"], "architect")
        self.assertEqual(self.cli("stats")["compat"]["delegations"], 1)
        self.cli("dismiss", "a", "obsolete")
        self.cli("ack", "a", "1", "noted", cwd=self.peer, fail=True)
        self.cli("ack", "a", "1", "noted")
        self.assertEqual(self.cli("attention"), [])

    def test_board_import_out_of_order_and_explicit_recipient(self):
        self.cli(*self.args, "--id", "q")
        def sync(day, answer):
            (self.root / "q.json").write_text(json.dumps({"data": dict(
                ticket="T", status="answered", pane=str(self.peer), answer=answer,
                answeredAt=f"2026-12-{day}T01:00:00Z")}))
            return self.cli("sync", "--board-dir", self.root)[0]
        self.assertEqual(sync(12, "Yes")["trees"], [str(self.repo)])
        self.assertEqual(sync(13, "No")["revision"], 2)
        self.assertEqual(sync(12, "Yes")["answer"], "No")
        self.assertFalse(self.mail.exists())

    def test_failed_recipient_does_not_block_others(self):
        self.cli(*self.args, "--id", "q", "--to", self.peer, "--to", self.repo)
        self.git("worktree", "remove", self.peer)
        self.cli("resolve", "q", "Yes")
        self.cli("sync", "--deliver", fail=True)
        self.assertEqual(self.cli("show", "q")["sent"], [str(self.repo)])
        self.git("worktree", "add", "-q", "--detach", self.peer)
        self.assertEqual(self.cli("sync", "--deliver")[0]["errors"], {})
        self.assertEqual(len(list(self.mail.glob("*/new/*"))), 2)

    def test_bad_snapshot_isolated_and_local_override_preserved(self):
        self.cli(*self.args, "--id", "q")
        self.cli(*self.args, "--id", "b", "--key", "db")
        self.cli("resolve", "q", "No")
        (self.root / "q.json").write_text("[]")
        (self.root / "b.json").write_text(json.dumps(dict(
            ticket="T", status="answered", answer="Yes", answeredAt="2026-12-15T02:00:00Z")))
        self.cli("sync", "--board-dir", self.root, "--deliver", fail=True)
        self.assertIn("boardError", self.cli("show", "q"))
        self.assertEqual(self.cli("show", "b")["sent"], [str(self.repo)])
        (self.root / "q.json").write_text((self.root / "b.json").read_text())
        self.cli("sync", "--board-dir", self.root, "--deliver", fail=True)
        self.assertEqual(self.cli("show", "q")["answer"], "No")

    def test_reused_tree_on_another_branch_is_not_a_recipient(self):
        self.cli(*self.args, "--id", "q")
        self.cli("resolve", "q", "Yes")
        self.git("switch", "-qc", "other-topic")
        self.cli("sync", "--deliver", fail=True)
        self.cli("ack", "q", "1", "done", fail=True)
        self.assertFalse(self.mail.exists())
