# SPDX-License-Identifier: MIT
import base64
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from seconder import cli, clipboard, limits, panel, providers, runner, screen, sessions, setup, terminal

ANSWER = {"answer": "2", "check": "Add one and one."}
AGREE = {"verdict": "agree", "reason": "Correct sum.", "check": "Subtract one.", "correction": ""}
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")


def team(*names):
    return [{"provider": name, "model": "local:1b" if name == "ollama" else "",
             "effort": "low" if name == "codex" else "default"} for name in names]


def respond(obj, vote):
    return panel.packed({**vote, "request_id": obj["turns"][-1]["pending"]})


class Sessions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.dict(os.environ, {"XDG_STATE_HOME": tmp.name}))
        self.prepare = self.enterContext(patch.object(providers.Clients, "prepare"))
        self.refresh = self.enterContext(patch.object(limits, "refresh"))
        self.send = self.enterContext(patch.object(providers.Clients, "send", side_effect=lambda a, p, first:
                                      (panel.packed(ANSWER if first else AGREE), {"input": 5, "output": 7})))

    def test_wizard_preserves_order(self):
        picked = ["gemini", "codex", "grok"]
        with patch.object(setup, "choose", side_effect=[picked, "", "default", "", "low", "", "default"]), \
                patch.object(setup, "signin", return_value={}) as login:
            self.assertEqual(setup.wizard(), team(*picked))
        self.assertEqual([call.args[0] for call in login.call_args_list], picked)
        for invalid in (["codex"], ["codex", "codex"], ["gemini", "gemini"], ["codex", "nope"]):
            self.assertRaises(panel.Halt, sessions.names, team(*invalid))

    def test_codex_defaults_and_effort(self):
        with patch.object(setup, "choose", side_effect=["", "low", "test", "high"]):
            self.assertEqual(setup.configure("codex", {}, set()), team("codex")[0])
            chosen = setup.configure("codex", {"test": ["low", "high"]}, set())
        self.assertEqual(chosen["model"], "test")
        self.assertEqual(chosen["effort"], "high")
        self.assertRaises(panel.Halt, providers.Clients, 10, [], "invalid")

    def test_manual_chain_preserves_objections_and_authorship(self):
        obj = sessions.new(team("claude", "gemini", "grok"), "1+1?")
        sessions.run(obj, [])
        first = respond(obj, ANSWER)
        sessions.run(obj, [], first)
        self.assertEqual(sessions.state(obj), "waiting_for_reply")
        self.assertEqual(sessions.request_path(obj).stat().st_mode & 0o777, 0o600)
        sessions.run(obj, [], first)
        self.assertIn("does not match", obj["turns"][0]["report"]["error"])
        sessions.run(obj, [], respond(obj, AGREE | {"verdict": "unsure", "reason": "private marker"}))
        self.assertNotIn("private marker", sessions.request_path(obj).read_text())
        sessions.run(obj, [], respond(obj, AGREE))
        self.assertEqual(sessions.state(sessions.find()), "needs_review")
        self.assertEqual(obj["turns"][0]["report"]["submitted_bytes"], 0)
        self.assertTrue(all(c.get("manual") for c in obj["turns"][0]["report"]["calls"]))
        self.send.assert_not_called()
        self.prepare.assert_not_called()

    def test_multiple_limits_stop_before_spending_and_allow_retry(self):
        obj = sessions.new(team("codex", "claude", "gemini"), "Check.",
                           usage={"codex": limits.manual(100), "gemini": limits.manual(100)})
        sessions.run(obj, [])
        self.assertIn("codex, gemini", obj["turns"][0]["report"]["error"])
        self.prepare.assert_not_called()
        self.send.assert_not_called()
        obj["usage"].clear()
        sessions.run(obj, [])
        self.assertEqual(self.send.call_count, 1)
        obj["usage"]["gemini"] = limits.manual(100)
        sessions.run(obj, [], respond(obj, AGREE))
        self.assertEqual(sessions.state(obj), "incomplete")
        self.assertEqual(len(obj["turns"][0]["report"]["calls"]), 2)
        obj["usage"].clear()
        sessions.run(obj, [])
        sessions.run(obj, [], respond(obj, AGREE))
        self.assertEqual(sessions.state(obj), "agreement")
        self.assertEqual(self.send.call_count, 1)

    def test_client_limit_after_author_keeps_prior_work(self):
        obj = sessions.new(team("ollama", "codex"), "Check.")
        self.send.side_effect = [(panel.packed(ANSWER), None), providers.UsageLimit("limit"),
                                 (panel.packed(AGREE), None)]
        sessions.run(obj, [])
        self.assertEqual(limits.level(obj["usage"]["codex"]), 100)
        sessions.run(obj, [])
        self.assertEqual(self.send.call_count, 2)
        obj["usage"].clear()
        sessions.run(obj, [])
        self.assertEqual(self.send.call_count, 3)
        self.assertEqual(sessions.state(obj), "agreement")
        self.assertTrue(obj["turns"][0]["report"]["calls"][0]["restored"])

    def test_short_context_and_no_automatic_submission_on_resume(self):
        obj = sessions.new(team("codex", "ollama"), "Original.")
        sessions.run(obj, [])
        sessions.run(sessions.find(obj["id"][:5]), [])
        self.assertEqual(self.send.call_count, 2)
        sessions.run(obj, [], next_turn=sessions.follow(obj, "Second.", True))
        self.assertIn(b"Original.", self.send.call_args.args[1])
        sessions.run(obj, [], next_turn=sessions.follow(obj, "Third.", True))
        self.assertNotIn(b"Original.", self.send.call_args.args[1])
        self.assertIn(b"Second.", self.send.call_args.args[1])
        sessions.run(obj, [], next_turn=sessions.follow(obj, "Fourth.", False))
        self.assertNotIn(b"Third.", self.send.call_args.args[1])
        self.assertEqual(sessions.catalog("ORIG")[0][0]["turns"], 4)
        self.assertEqual(len(sessions.catalog("other")[0]), 0)

    def test_private_files_and_invalid_session(self):
        obj = sessions.new(team("codex", "ollama"), "Private.")
        folder = sessions.directory(obj["id"])
        self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
        path = folder / "session.json"
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        path.write_text(path.read_text().replace("Private", "Modified"))
        self.assertEqual(sessions.catalog(), ([], 1))
        self.assertRaises(panel.Halt, sessions.read, "../outside")
        path.unlink()
        path.symlink_to("missing")
        self.assertEqual(sessions.catalog(), ([], 1))

    def test_stale_session_does_not_run(self):
        obj = sessions.new(team("codex", "ollama"), "Private.")
        stale = sessions.find()
        sessions.save(obj)
        self.assertRaises(panel.Halt, sessions.run, stale, [])
        self.send.assert_not_called()

    def test_listing_and_show_are_offline(self):
        obj = sessions.new(team("codex", "ollama"), "One question.")
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            self.assertEqual(cli.main(["sessions", "--json"]), 0)
        self.assertEqual(json.loads(buf.getvalue())["sessions"][0]["id"], obj["id"])
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            self.assertEqual(cli.main(["resume", "--last", "--show"]), 0)
        self.assertIn("One question.", buf.getvalue())
        self.send.assert_not_called()
        self.prepare.assert_not_called()
        self.refresh.assert_not_called()

    def test_attachments_are_bound_and_do_not_recur(self):
        obj = sessions.new(team("codex", "ollama"), "First.", [PNG, PNG])
        saved = sessions.attachments(obj)
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0][1], PNG)
        sessions.run(obj, [])
        self.assertIn(b"attached_images", self.send.call_args.args[1])
        sessions.run(obj, [], next_turn=sessions.follow(obj, "Second.", True))
        self.assertNotIn(b"attached_images", self.send.call_args.args[1])
        self.assertEqual(sessions.attachments(obj), [])
        self.assertRaises(panel.Halt, clipboard.filename, b"not an image")

    def test_image_tampering_stops_before_calls(self):
        obj = sessions.new(team("codex", "ollama"), "Question.", [PNG])
        path = sessions.directory(obj["id"]) / obj["turns"][0]["images"][0]
        path.write_bytes(b"changed")
        self.assertRaises(panel.Halt, sessions.run, obj, [])
        self.send.assert_not_called()

    def test_limits_redaction_and_alerts(self):
        reading = limits.snapshot({"accountId": "private",
                                   "rateLimits": {"primary": {"usedPercent": 80, "windowDurationMins": 300},
                                                  "secondary": {"usedPercent": 4, "resetsAt": 1},
                                                  "credits": {"other": "private"}}})
        self.assertNotIn("private", str(reading))
        self.assertIn("WARNING", limits.status("codex", reading))
        self.assertEqual(limits.level(reading), 80)
        self.assertEqual(len(limits.active(reading)), 1)
        self.assertIn("Unknown", limits.status("grok", {}))
        self.assertIn("LIMIT", limits.status("codex", limits.snapshot({"ordinaryUsageAllowed": False})))
        with patch("time.time", return_value=time.time() + 10):
            self.assertRaises(panel.Halt, limits.manual, 100, 1)

    def test_terminal_selection_and_sanitizing(self):
        self.assertEqual(screen.selection(["abc", "def"], (1, 1), (0, 1)), "bc\nde")
        self.assertEqual(screen.clean("a\x1b[2Jb\u202ec"), "abc")
        with patch.object(clipboard, "backend", return_value=["clip"]), \
                patch.object(clipboard.subprocess, "run") as call:
            self.assertIn("3 characters", clipboard.copy("aµc"))
            self.assertEqual(call.call_args.kwargs["input"], "aµc".encode())

    def test_drag_preserves_actual_newlines_only(self):
        lines, soft = screen.wrap("abcdefghij\n次行", 4)
        self.assertEqual(lines, ["abcd", "efgh", "ij", "次行"])
        self.assertEqual(screen.cell_index("次行", 2), 1)
        self.assertEqual(screen.selection(lines, (3, 1), (0, 2), soft), "cdefghij\n次行")

    def test_manual_handoff_image_and_offline_view(self):
        obj = sessions.new(team("gemini", "grok"), "Read.", [PNG])
        sessions.run(obj, [])
        self.assertIn(clipboard.filename(PNG), sessions.request_path(obj).read_text())
        self.assertIn("Image", terminal.transcript(sessions.find()))
        self.assertEqual(self.send.call_count, 0)


class AttachmentTransport(unittest.TestCase):
    def test_codex_receives_temp_image_and_uses_effort(self):
        client = providers.Clients(5, [], "high")
        client.paths["codex"] = "/codex"
        client.images = [(clipboard.filename(PNG), PNG)]
        captured = []

        def simulate(cmd, raw, env, folder, caps, cancelled):
            path = Path(cmd[cmd.index("--image") + 1])
            self.assertEqual(path.read_bytes(), PNG)
            self.assertIn('model_reasoning_effort="high"', cmd)
            captured.append(path)
            return runner.RunResult("exit", 0, [b'{"type":"item.completed","item":{"type":"agent_message","text":"ok"}}',
                                                b'{"type":"turn.completed"}'])

        with patch.object(runner, "run", side_effect=simulate):
            client.send("codex", b"example", True)
        self.assertFalse(captured[0].exists())

    def test_ollama_receives_base64_image(self):
        client = providers.Clients(5, [])
        client.images = [(clipboard.filename(PNG), PNG)]
        client.pins["local:1b"] = "a" * 64
        tags = {"models": [{"name": "local:1b", "details": {"format": "gguf"}, "digest": "a" * 64}]}
        reply = {"done": True, "done_reason": "stop", "model": "local:1b",
                 "message": {"role": "assistant", "content": "ok"}}
        with patch.object(client, "ollama", side_effect=[tags, reply, tags]) as request:
            client.send("ollama:local:1b", b"example", True)
            images = request.call_args_list[1].args[0]["messages"][1]["images"]
            self.assertEqual(base64.b64decode(images[0]), PNG)
