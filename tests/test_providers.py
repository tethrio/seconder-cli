# SPDX-License-Identifier: MIT
import json
import os
import sys
import unittest
from unittest.mock import patch

from seconder import panel, providers, runner


def events(*items):
    return [json.dumps(i).encode() for i in items]


MESSAGE = {"type": "item.completed", "item": {"type": "agent_message", "text": "hello"}}
DONE = {"type": "turn.completed", "usage": {"input_tokens": 100, "output_tokens": 5,
                                           "cached_input_tokens": 50}}
CLAUDE = {"type": "result", "subtype": "success", "is_error": False, "result": "reply",
          "usage": {"input_tokens": 40, "output_tokens": 12, "cache_read_input_tokens": 20}}
TAG = {"name": "m:1", "digest": "a" * 64, "details": {"format": "gguf"}}


class Providers(unittest.TestCase):
    def test_codex_counters_and_completion(self):
        text, usage = providers.codex_reply(events(MESSAGE, DONE))
        self.assertEqual(text, "hello")
        self.assertEqual(usage, {"input": 100, "output": 5, "cached_input": 50})

    def test_no_actions_or_partial_codex_results(self):
        action = {"type": "item.started", "item": {"type": "command_execution"}}
        for rows in [[MESSAGE], [MESSAGE, DONE, DONE], [MESSAGE, MESSAGE, DONE],
                     [action, MESSAGE, DONE], [{"type": "error"}, MESSAGE, DONE], [DONE]]:
            self.assertRaises(panel.Halt, providers.codex_reply, events(*rows))

    def test_claude_counters_and_errors(self):
        text, usage = providers.claude_reply(events(CLAUDE))
        self.assertEqual((text, usage), ("reply", {"input": 40, "output": 12, "cache_read": 20}))
        for override in [{"num_turns": 2}, {"is_error": True}, {"permission_denials": ["tool"]},
                         {"subtype": "error"}, {"type": "other"}]:
            self.assertRaises(panel.Halt, providers.claude_reply, events(CLAUDE | override))

    def test_no_inferred_usage(self):
        _, usage = providers.codex_reply(events(MESSAGE, DONE | {"usage": {}}))
        self.assertIsNone(usage)
        self.assertIsNone(providers.measured({"count": True}, {"input": "count"}))

    def test_flags_and_data_channel(self):
        clients = providers.Clients(15, [])
        clients.paths = dict(codex="/test/codex", claude="/test/claude")
        for name, lines in [("codex", events(MESSAGE, DONE)), ("claude", events(CLAUDE))]:
            with patch.object(runner, "run", return_value=runner.RunResult(runner.EXIT, 0, lines)) as proc:
                clients.send(name, b"private example", True)
            argv, stdin, env, cwd, *_ = proc.call_args.args
            self.assertNotIn("private example", str(argv))
            self.assertEqual(stdin, b"private example")
            self.assertFalse(os.path.exists(cwd))
            if name == "codex":
                for option in ["--ephemeral", "--ignore-user-config", "read-only", "shell_tool"]:
                    self.assertIn(option, argv)
            else:
                self.assertEqual(argv[argv.index("--tools") + 1], "")
                self.assertIn("--safe-mode", argv)
                self.assertIn("--strict-mcp-config", argv)

    def test_sign_in_delegates_to_official_client(self):
        for name, args in [("codex", ["login"]), ("claude", ["auth", "login"])]:
            with patch.object(providers, "program", return_value="/bin/client"), \
                    patch.object(providers.subprocess, "call", return_value=0) as call:
                self.assertEqual(providers.login(name), 0)
                self.assertEqual(call.call_args.args[0], ["/bin/client", *args])
                self.assertNotIn("stdout", call.call_args.kwargs)

    def test_environment_excludes_keys_and_relative_paths(self):
        with patch.dict(os.environ, {"PATH": ".:/usr/bin:bin", "ANTHROPIC_API_KEY": "dummy",
                                     "OPENAI_API_KEY": "dummy", "CODEX_API_KEY": "dummy"}, clear=True):
            self.assertEqual(providers.environment(), {"PATH": "/usr/bin"})

    def test_sign_in_type_checked_without_printing_account(self):
        for name, line in [("codex", b"API key"), ("claude", b'{"loggedIn":true,"authMethod":"api"}')]:
            with patch.object(providers, "program", return_value="fake"), \
                    patch.object(runner, "run", return_value=runner.RunResult("exit", 0, [line])):
                self.assertRaises(panel.Halt, providers.Clients(10, []).prepare, [name])

    def test_rate_limit_no_retry(self):
        with patch.object(runner, "run", return_value=runner.RunResult("exit", 1, [b"weekly limit"])) as run:
            with self.assertRaisesRegex(panel.Halt, "usage limit"):
                providers.Clients(10, []).invoke("claude", ["test"])
            run.assert_called_once()

    def test_local_only_tags_and_drift(self):
        for override in [{"remote_host": "example"}, {"remote_model": "x"}, {"name": "x:cloud"},
                         {"details": {}}, {"digest": ""}]:
            self.assertEqual(providers.local_models({"models": [TAG | override]}), {})
        clients = providers.Clients(10, [])
        with patch.object(clients, "ollama", return_value={"models": [TAG]}) as request:
            clients.prepare(["ollama:m:1"])
            request.return_value = {"models": [TAG | {"digest": "b" * 64}]}
            self.assertRaises(panel.Halt, clients.send, "ollama:m:1", b"text", True)
            self.assertTrue(all(not c.args for c in request.call_args_list))

    def test_deadline_and_cancel(self):
        for client in [providers.Clients(0, []), providers.Clients(10, [2])]:
            with patch.object(runner, "run") as run:
                self.assertRaises(panel.Halt, client.invoke, "codex", ["fake"])
                run.assert_not_called()

    def test_supervision_and_caps(self):
        for code, expected in [("print('ok')", runner.EXIT), ("print('a' * 256)", runner.OVERSIZE),
                               ("import time; time.sleep(10)", runner.TIMEOUT)]:
            result = runner.run([sys.executable, "-I", "-S", "-c", code], b"", {}, "/",
                                runner.Limits(1, 32, 128, 32), [])
            self.assertEqual(result.reason, expected)
