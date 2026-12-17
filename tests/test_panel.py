# SPDX-License-Identifier: MIT
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from seconder import cli, panel, providers

TASK = "Which input is out of range?"
NAMES = ["codex", "ollama:test:2b"]
THIRD = "ollama:example:1b"
DRAFT = {"answer": "Zero.", "check": "Pass zero to the function."}
VOTE = {"verdict": "agree", "reason": "The minimum is one.", "check": "Compare 0 and 1.",
        "correction": ""}
USAGE = {"input": 20, "output": 15}


def example(agent, prompt, first):
    return panel.packed(DRAFT if first else VOTE), USAGE


class Panel(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.data = panel.task_input(TASK, [], 5000)
        self.saved = self.folder / "saved.json"

    def exercise(self, *args, send=example):
        with patch.object(providers.Clients, "prepare") as prepare, \
                patch.object(providers.Clients, "send", side_effect=send) as submit, \
                contextlib.redirect_stdout(io.StringIO()) as out, \
                contextlib.redirect_stderr(io.StringIO()):
            code = cli.main(["ask", TASK, "--agent", "codex", "--agent", "ollama:test:2b", *args])
        return code, out.getvalue(), prepare, submit

    def test_plan_makes_no_call_and_no_save(self):
        code, text, prepare, submit = self.exercise("--plan", "--json", "--save", str(self.saved))
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(text)["state"], "plan")
        prepare.assert_not_called()
        submit.assert_not_called()
        self.assertFalse(self.saved.exists())

    def test_distinct_agents_and_limits(self):
        for names in [["codex"], ["codex", "codex"], ["ollama:test:2b", "a/b"],
                      ["ollama:test:2b", "ollama:missing-tag"], ["ollama:test:2b", "codex:-flag"],
                      [f"codex:m{i}" for i in range(7)]]:
            with self.subTest(names), self.assertRaises(panel.Halt):
                panel.agents(names, None)

    def test_optional_agent_skips_even_authentication(self):
        code, text, prepare, submit = self.exercise("--if-disputed", THIRD, "--json")
        self.assertEqual(code, 0)
        prepare.assert_called_once_with(NAMES)
        self.assertEqual(submit.call_count, 2)
        self.assertEqual(json.loads(text)["skipped"], [THIRD])

    def test_same_draft_no_review_history_no_majority(self):
        seen = []

        def send(agent, prompt, first):
            seen.append(prompt)
            if agent == "ollama:test:2b":
                return panel.packed(VOTE | {"verdict": "revise", "reason": "reviewer-only marker",
                                             "correction": "Check the upper limit too."}), USAGE
            return example(agent, prompt, first)

        code, text, _, _ = self.exercise("--if-disputed", THIRD, "--json", send=send)
        report = json.loads(text)
        self.assertEqual((code, report["state"]), (5, "needs_review"))
        self.assertEqual(len(seen), 3)
        self.assertEqual(seen[1], seen[2])
        self.assertNotIn(b"reviewer-only marker", seen[2])
        self.assertEqual(report["submitted_bytes"], sum(map(len, seen)))

    def test_missing_and_ambiguous_replies(self):
        for raw in ['{"verdict":"agree","verdict":"revise"}', "[]", "broken",
                    panel.packed(VOTE | {"verdict": "revise"}),
                    panel.packed(VOTE | {"reason": ""}), panel.packed(VOTE | {"correction": "fix"}),
                    panel.packed(VOTE | {"reason": "a" * 901}),
                    panel.packed(VOTE | {"verdict": "maybe"}), panel.packed(VOTE | {"tool": "x"})]:
            with self.subTest(raw), self.assertRaises(panel.Halt):
                panel.parse_reply(raw, False)

    def test_unsure_requires_review(self):
        def send(agent, prompt, first):
            return panel.packed(DRAFT if first else VOTE | {"verdict": "unsure"}), None
        code, text, _, _ = self.exercise("--json", send=send)
        self.assertEqual(code, 5)
        self.assertIsNone(json.loads(text)["calls"][0]["usage"])

    def test_byte_budget_before_first_and_second_request(self):
        code, _, prepare, _ = self.exercise("--budget-bytes", "5")
        self.assertEqual(code, 2)
        prepare.assert_not_called()
        floor = panel.plan(self.data, NAMES, None, 10000)["min_bytes"]
        code, text, _, submit = self.exercise("--budget-bytes", str(floor), "--json")
        self.assertEqual(code, 4)
        self.assertEqual(submit.call_count, 1)
        self.assertEqual(json.loads(text)["state"], "incomplete")

    def test_saved_draft_survives_limit_without_regeneration(self):
        def stop(agent, prompt, first):
            if not first:
                raise panel.Halt("limit")
            return example(agent, prompt, first)

        code, _, _, _ = self.exercise("--save", str(self.saved), send=stop)
        self.assertEqual(code, 4)
        self.assertEqual(self.saved.stat().st_mode & 0o777, 0o600)
        code, text, prepare, calls = self.exercise("--reuse", str(self.saved), "--json")
        self.assertEqual(code, 0)
        prepare.assert_not_called()
        self.assertEqual(calls.call_count, 1)
        imported = json.loads(text)["calls"][0]
        self.assertTrue(imported["reused"])
        self.assertIsNone(imported["usage"])
        self.assertEqual(imported["prompt_bytes"], 0)
        self.assertEqual(imported["reply"], DRAFT)

    def test_stale_draft_rejected(self):
        file = self.folder / "case.c"
        file.write_text("a")
        self.exercise("--save", str(self.saved), "--file", str(file))
        data = panel.task_input(TASK, [file], 8000)
        for changed, agent in [(data | {"task": "different"}, "codex"), (data, "ollama:test:2b")]:
            with self.assertRaises(panel.Halt):
                panel.reuse_draft(self.saved, changed, agent)
        file.write_text("b")
        code, _, prepare, _ = self.exercise("--reuse", str(self.saved), "--file", str(file))
        self.assertEqual(code, 2)
        prepare.assert_not_called()

    def test_existing_report_preserved(self):
        self.saved.write_text("keep")
        code, _, prepare, _ = self.exercise("--save", str(self.saved))
        self.assertEqual(code, 2)
        prepare.assert_not_called()
        self.assertEqual(self.saved.read_text(), "keep")

    def test_missing_numeric_boundary_stops_before_review(self):
        for term in ["126", "1", "25"]:
            def send(agent, prompt, first):
                return panel.packed({"answer": "0, 124, 125", "check": term}), USAGE
            code, text, _, submit = self.exercise("--require", term, "--json", send=send)
            self.assertEqual(code, 5)
            self.assertEqual(submit.call_count, 1)
            self.assertEqual(json.loads(text)["missing"], [term])

    def test_terms_are_literal_and_local(self):
        code, text, _, submit = self.exercise("--require", "Zero.", "--json")
        self.assertEqual(code, 0)
        self.assertNotIn(b"Zero.", submit.call_args_list[0].args[1])
        code, _, _, submit = self.exercise("--require", "Z.ro", "--json")
        self.assertEqual((code, submit.call_count), (5, 1))

    def test_missing_term_on_reused_answer_spends_no_calls(self):
        self.exercise("--save", str(self.saved))
        code, text, prepare, calls = self.exercise("--require", "126", "--reuse", str(self.saved), "--json")
        self.assertEqual(code, 5)
        self.assertEqual(json.loads(text)["submitted_bytes"], 0)
        calls.assert_not_called()
        prepare.assert_not_called()

    def test_inputs_are_explicit_text_only(self):
        f = self.folder / "sample"
        f.write_text("µ")
        self.assertEqual(panel.task_input("ok", [f], 10)["files"], {"sample": "µ"})
        link = self.folder / "link"
        link.symlink_to(f)
        for files, cap in [([link], 100), ([f, f], 100), ([f], 1)]:
            with self.assertRaises(panel.Halt):
                panel.task_input("task", files, cap)
        f.write_bytes(b"\x00")
        self.assertRaises(panel.Halt, panel.read_file, f, 100)

    def test_no_raw_stale_answer_in_error(self):
        self.saved.write_text('{"schema":"untrusted"}')
        self.assertRaises(panel.Halt, panel.reuse_draft, self.saved, self.data, "codex")

    def test_compact_keeps_names_and_distinct_text(self):
        copies = {"a": "µ" * 200, "b": "µ" * 200, "c": "µ" * 199, "d": "a"}
        data = self.data | {"files": copies}
        for draft in (None, DRAFT):
            raw = panel.packet(data, draft, compact=True)
            self.assertLess(len(raw), len(panel.packet(data, draft)))
            body = json.loads(raw.split(b"\n", 1)[1])
            self.assertEqual(body["same_content_as"], {"b": "a"})
            self.assertEqual(body["files"] | {"b": body["files"]["a"]}, copies)
            self.assertEqual(body.get("draft"), draft)
        tiny = self.data | {"files": {"a": "x", "b": "x"}}
        self.assertEqual(panel.compact_input(tiny), tiny)
        self.assertNotIn(b'"files"', panel.packet(self.data, compact=True))

    def test_compact_cannot_weaken_verdict_validation_or_switch_prompt_on_reuse(self):
        def contradict(agent, prompt, first):
            if first:
                return example(agent, prompt, first)
            return panel.packed(VOTE | {"correction": "Wrong."}), USAGE

        code, _, _, _ = self.exercise("--compact", "--save", str(self.saved), send=contradict)
        self.assertEqual(code, 4)
        code, _, prepare, submit = self.exercise("--reuse", str(self.saved))
        self.assertEqual(code, 2)
        prepare.assert_not_called()
        submit.assert_not_called()
        code, _, _, submit = self.exercise("--compact", "--reuse", str(self.saved))
        self.assertEqual((code, submit.call_count), (0, 1))
        self.assertEqual(self.exercise("--agent", "manual:claude", "--plan", "--compact")[0], 2)

    def test_stop_before_partial_set_of_mandatory_reviews(self):
        floor = panel.plan(self.data, NAMES + [THIRD], None, 48000)["min_bytes"]
        growth = len(panel.packet(self.data, DRAFT)) - len(panel.packet(self.data, {"answer": "", "check": ""}))
        code, text, _, submit = self.exercise("--agent", THIRD, "--budget-bytes", str(floor + growth), "--json")
        self.assertEqual((code, submit.call_count), (4, 1))
        self.assertEqual(len(json.loads(text)["calls"]), 1)
        code, _, _, submit = self.exercise("--agent", THIRD, "--budget-bytes", str(floor + growth * 2))
        self.assertEqual((code, submit.call_count), (0, 3))

    def test_local_review_size_limit_prevents_unusable_cloud_request(self):
        path = self.folder / "large"
        path.write_text("x" * 5900)
        code, _, prepare, submit = self.exercise("--file", str(path))
        self.assertEqual(code, 2)
        prepare.assert_not_called()
        submit.assert_not_called()

    def test_resume_after_failure_retains_dissent_and_retries_only_missing_review(self):
        for verdict in ("revise", "unsure"):
            def interrupted(agent, prompt, first):
                if first:
                    return example(agent, prompt, first)
                if agent == THIRD:
                    raise panel.Halt("limit")
                return panel.packed(VOTE | {"verdict": verdict, "reason": "private objection",
                                            "correction": "Try one."}), USAGE

            path = self.folder / verdict
            args = ["--agent", THIRD, "--compact", "--require", "Zero", "--json"]
            self.assertEqual(self.exercise(*args, "--save", str(path), send=interrupted)[0], 4)
            args += ["--resume", str(path)]
            _, plan, _, submit = self.exercise(*args, "--plan")
            self.assertNotIn("private objection", plan)
            submit.assert_not_called()
            code, text, _, submit = self.exercise(*args)
            report = json.loads(text)
            self.assertEqual((code, report["state"], report["resumed"]), (5, "needs_review", 2))
            self.assertEqual(submit.call_count, 1)
            self.assertEqual(submit.call_args.args[0], THIRD)
            self.assertNotIn(b"private objection", submit.call_args.args[1])
            self.assertEqual(report["calls"][1]["reply"]["verdict"], verdict)
            self.assertEqual(json.loads(plan)["min_bytes"], len(submit.call_args.args[1]))
            self.assertEqual(report["submitted_bytes"], report["min_bytes"])

    def test_resume_complete_then_extend(self):
        self.exercise("--save", str(self.saved))
        args = ["--resume", str(self.saved), "--json"]
        second = self.folder / "again"
        code, text, prepare, submit = self.exercise(*args, "--save", str(second))
        prepare.assert_not_called()
        submit.assert_not_called()
        result = json.loads(text)
        self.assertEqual((code, result["min_bytes"], result["prepared_bytes"], result["submitted_bytes"]),
                         (0, 0, 0, 0))
        for call in result["calls"]:
            self.assertTrue(call["reused"])
            self.assertIsNone(call["usage"])
        code, _, _, submit = self.exercise("--resume", str(second), "--agent", THIRD)
        self.assertEqual((code, submit.call_count), (0, 1))
        self.assertEqual(submit.call_args.args[0], THIRD)

    def test_resume_rejects_stale_inputs_settings_and_changed_replies(self):
        path = self.folder / "case.c"
        path.write_text("first")
        self.exercise("--file", str(path), "--save", str(self.saved))
        old = json.loads(self.saved.read_text())
        args = ["--resume", str(self.saved), "--file", str(path)]

        def refused(*extra):
            code, _, prepare, submit = self.exercise(*args, *extra)
            self.assertEqual(code, 2)
            prepare.assert_not_called()
            submit.assert_not_called()

        for extra in (["--compact"], ["--require", "Zero"], ["--if-disputed", THIRD],
                      ["--agent", "manual:claude"]):
            refused(*extra)
        path.write_text("changed")
        refused()
        path.write_text("first")
        for key, value in (("agents", NAMES[::-1]), ("calls", old["calls"][:1]), ("calls", None),
                           ("local_models", None)):
            changed = old | {key: value}
            changed.pop("checkpoint_sha256")
            changed["checkpoint_sha256"] = panel.fingerprint(changed)
            self.saved.write_text(json.dumps(changed))
            refused()
        old["calls"][1]["reply"]["reason"] = "edited"
        self.saved.write_text(json.dumps(old))
        refused()
        old["calls"][0]["reply"]["answer"] = "changed draft"
        old.pop("checkpoint_sha256")
        old["checkpoint_sha256"] = panel.fingerprint(old)
        self.saved.write_text(json.dumps(old))
        refused()

    def test_resume_does_not_remove_reviewers_or_change_conditional_policy(self):
        self.exercise("--agent", THIRD, "--save", str(self.saved))
        self.assertEqual(self.exercise("--resume", str(self.saved))[0], 2)
        conditional = self.folder / "extra"
        self.exercise("--if-disputed", THIRD, "--save", str(conditional))
        self.assertEqual(self.exercise("--resume", str(conditional), "--agent", THIRD)[0], 2)

    def test_resume_missing_requirements_remains_offline(self):
        self.exercise("--require", "126", "--save", str(self.saved))
        code, text, _, submit = self.exercise("--require", "126", "--resume", str(self.saved), "--json")
        self.assertEqual((code, json.loads(text)["missing"]), (5, ["126"]))
        submit.assert_not_called()

    def test_resume_detects_changed_copy_and_rejects_edited_answer_on_reuse(self):
        a, b = self.folder / "a", self.folder / "b"
        a.write_text("example" * 40)
        b.write_text(a.read_text())
        opts = ["--file", str(a), "--file", str(b), "--compact"]
        self.exercise(*opts, "--save", str(self.saved))
        b.write_text(a.read_text() + ".")
        code, _, _, submit = self.exercise(*opts, "--resume", str(self.saved))
        self.assertEqual((code, submit.call_count), (2, 0))
        b.write_text(a.read_text())
        report = json.loads(self.saved.read_text())
        report["calls"][0]["reply"]["answer"] = "One."
        self.saved.write_text(json.dumps(report))
        code, _, _, submit = self.exercise(*opts, "--reuse", str(self.saved))
        self.assertEqual((code, submit.call_count), (2, 0))

    def test_resume_does_not_reuse_a_failed_review(self):
        def fail(agent, prompt, first):
            return example(agent, prompt, first) if first else ("{}", USAGE)

        self.exercise("--save", str(self.saved), send=fail)
        code, _, _, submit = self.exercise("--resume", str(self.saved))
        self.assertEqual((code, submit.call_count), (0, 1))
        self.assertEqual(submit.call_args.args[0], NAMES[1])

    def test_resume_keeps_completed_local_model_identity(self):
        def prepare(clients, names):
            clients.pins["test:2b"] = "a" * 64

        with patch.object(providers.Clients, "prepare", prepare), \
                patch.object(providers.Clients, "send", side_effect=example), \
                contextlib.redirect_stdout(io.StringIO()):
            args = ["ask", TASK, "--agent", NAMES[0], "--agent", NAMES[1]]
            self.assertEqual(cli.main(args + ["--save", str(self.saved)]), 0)
        calls, pins = panel.resume_calls(self.saved, self.data, NAMES + [THIRD], [], False)
        self.assertEqual(len(calls), 2)
        self.assertEqual(pins, {"test:2b": "a" * 64})
