# SPDX-License-Identifier: MIT
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from seconder import cli, panel, providers

AUTHOR = {"answer": "4", "check": "Add two and two."}
VOTE = {"verdict": "agree", "reason": "Correct sum", "check": "4 minus 2 equals 2.", "correction": ""}
TASK = "What is two plus two?"
MANUAL = "manual:claude"


class Exchange(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.exchange = self.dir / "private"
        self.response = self.dir / "reply.json"
        self.calls = []

    def submit(self, agent, raw, first):
        self.calls.append(agent)
        self.assertFalse(agent.startswith("manual:"))
        return panel.packed(AUTHOR if first else VOTE), {"input": 50, "output": 12}

    def invoke(self, users=("codex", MANUAL), task=TASK, extra=None, reply=False):
        args = ["ask", task, "--json", "--handoff", str(self.exchange)]
        for name in users:
            args += ["--agent", name]
        if extra:
            args.extend(extra)
        if reply:
            args += ["--reply", str(self.response)]
        with patch.object(providers.Clients, "prepare") as prepare, \
                patch.object(providers.Clients, "send", side_effect=self.submit), \
                contextlib.redirect_stdout(io.StringIO()) as output, \
                contextlib.redirect_stderr(io.StringIO()):
            code = cli.main(args)
        for call in prepare.call_args_list:
            self.assertFalse(any(a.startswith("manual:") for a in call.args[0]))
        return code, json.loads(output.getvalue() or "{}")

    def respond(self, content):
        state = json.loads((self.exchange / "state.json").read_text())
        self.response.write_text(json.dumps({"request_id": state["request_id"], **content}))

    def test_manual_reviewer_never_launches_and_resume_reuses_author(self):
        code, report = self.invoke()
        self.assertEqual((code, report["state"]), (6, "waiting_for_reply"))
        self.assertEqual(self.exchange.stat().st_mode & 0o777, 0o700)
        for path in self.exchange.iterdir():
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertIn(TASK, (self.exchange / "request.txt").read_text())
        self.respond(VOTE)
        code, report = self.invoke(reply=True)
        self.assertEqual((code, report["state"]), (0, "agreement"))
        self.assertEqual(report["submitted_bytes"], 0)
        self.assertGreater(report["prepared_bytes"], 0)
        self.assertTrue(report["calls"][0]["restored"])
        self.assertTrue(report["calls"][1]["manual"])
        self.assertIsNone(report["calls"][1]["usage"])
        self.assertEqual(self.calls, ["codex"])

    def test_manual_author_requests_no_sign_in_before_reply(self):
        users = [MANUAL, "codex"]
        self.assertEqual(self.invoke(users)[0], 6)
        self.assertFalse(self.calls)
        self.respond(AUTHOR)
        self.assertEqual(self.invoke(users, reply=True)[0], 0)
        self.assertEqual(self.calls, ["codex"])

    def test_wrong_request_never_reaches_following_client(self):
        users = [MANUAL, "codex"]
        self.invoke(users)
        self.respond(AUTHOR | {"request_id": "wrong"})
        self.assertEqual(self.invoke(users, reply=True)[0], 4)
        self.respond(AUTHOR)
        self.assertEqual(self.invoke(users, task="different", reply=True)[0], 2)
        self.assertEqual(self.invoke([MANUAL, "ollama:small:1b"], reply=True)[0], 2)
        (self.exchange / "request.txt").write_text("changed")
        self.assertEqual(self.invoke(users, reply=True)[0], 4)
        self.assertFalse(self.calls)

    def test_reject_automatic_claude_before_any_provider_call(self):
        with patch.object(providers.Clients, "prepare") as prepare, \
                patch.object(providers.subprocess, "call") as launch, \
                contextlib.redirect_stderr(io.StringIO()):
            for name in ["claude", "claude:sonnet", MANUAL]:
                self.assertEqual(cli.main(["ask", TASK, "--agent", "codex", "--agent", name]), 2)
            with self.assertRaises(SystemExit):
                cli.main(["login", "claude"])
            with self.assertRaises(panel.Halt):
                providers.login("claude")
            prepare.assert_not_called()
            launch.assert_not_called()
        self.assertNotIn("claude", providers.NATIVE)
        self.assertNotIn("CLAUDE_CONFIG_DIR", providers.environment())

    def test_existing_directory_blocks_repeat_charges(self):
        self.invoke()
        self.assertEqual(self.invoke()[0], 2)
        self.assertEqual(self.calls, ["codex"])

    def test_distinct_handoffs_cannot_reuse_the_same_reply(self):
        self.invoke()
        self.respond(VOTE)
        self.exchange = self.dir / "second"
        self.invoke()
        self.assertEqual(self.invoke(reply=True)[0], 4)

    def test_plan_is_offline(self):
        self.assertEqual(self.invoke(extra=["--plan"])[0], 0)
        self.assertFalse(self.exchange.exists())
        self.assertEqual(self.calls, [])

    def test_malformed_or_conflicting_reply_cannot_pass(self):
        self.invoke()
        self.response.write_text('{"request_id":"a","request_id":"b"}')
        self.assertEqual(self.invoke(reply=True)[0], 2)
        self.respond(VOTE | {"correction": "Change it"})
        self.assertEqual(self.invoke(reply=True)[0], 4)
        self.respond(VOTE | {"verdict": "unsure"})
        self.assertEqual(self.invoke(reply=True)[0], 5)
        self.assertEqual(self.calls, ["codex"])

    def test_multiple_manual_participants_rejected(self):
        self.assertEqual(self.invoke([MANUAL, "manual:extra"])[0], 2)
        self.assertFalse(self.exchange.exists())

    def test_unsafe_directory_rejected(self):
        self.invoke()
        self.respond(VOTE)
        os.chmod(self.exchange, 0o755)
        self.assertEqual(self.invoke(reply=True)[0], 2)
        self.assertEqual(self.calls, ["codex"])
