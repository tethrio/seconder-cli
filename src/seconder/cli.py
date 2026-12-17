# SPDX-License-Identifier: MIT
import argparse
import json
import os
import signal
import sys

from . import __version__, panel, providers
from .sanitize import for_terminal


def parser():
    p = argparse.ArgumentParser(prog="seconder", description="One task, independent second opinions.")
    p.add_argument("--version", action="version", version=__version__)
    actions = p.add_subparsers(dest="action", required=True)
    actions.add_parser("status", help="check provider sign-ins without showing account details")
    login = actions.add_parser("login", help="open the provider's own sign-in")
    login.add_argument("provider", choices=providers.NATIVE)
    ask = actions.add_parser("ask", help="ask one agent and have the others check its answer")
    source = ask.add_mutually_exclusive_group(required=True)
    source.add_argument("task", nargs="?", help="one question")
    source.add_argument("--task-file", help="read the task from a text file")
    ask.add_argument("--file", action="append", default=[], help="share this text file with every agent")
    ask.add_argument("--agent", action="append", required=True, help="repeat for each agent, author first")
    ask.add_argument("--if-disputed", metavar="AGENT", help="extra reviewer for disputed answers")
    ask.add_argument("--require", action="append", default=[], metavar="TERM",
                     help="stop before reviews if this whole term is missing from the draft")
    ask.add_argument("--budget-bytes", type=int, default=48000, help="total task prompt bytes across agents")
    ask.add_argument("--timeout", type=int, default=300, help="whole run in seconds")
    ask.add_argument("--plan", action="store_true", help="preview without contacting providers")
    ask.add_argument("--save", metavar="FILE", help="write a new private JSON report")
    ask.add_argument("--reuse", metavar="FILE", help="reuse a matching draft from your own report")
    ask.add_argument("--json", action="store_true", help="machine-readable output")
    return p


def display(report):
    print("Agents   " + ", ".join(report["agents"]))
    print("Files    " + (", ".join(report["input_files"]) or "none"))
    print(f"Budget   {report['budget_bytes']} prompt bytes")
    if report["conditional"]:
        print("Only on disagreement or uncertainty   " + report["conditional"])
    if report["reused_draft"]:
        print("Imported the first answer from your file. Authorship is unverified.")
    if report["required"]:
        print("Required terms  " + json.dumps(report["required"]))
    if report["state"] == "plan":
        print(f"Minimum  {report['min_bytes']} prompt bytes before adding the answer")
        print("Plan only. No provider contacted.")
        return
    for call in report["calls"]:
        print(f"\n{call['role'].upper()}   {call['agent']}")
        for k, v in call.get("reply", {}).items():
            if v:
                print(f"{k.capitalize():12} {v}")
        print("Tokens       " + (", ".join(f"{k} {v}" for k, v in call["usage"].items())
                                    if call["usage"] else "unknown"))
    requests = sum(1 for call in report["calls"] if not call.get("reused"))
    print(f"\n{report['state']}   {requests} requests, {report['submitted_bytes']} prompt bytes")
    if report["skipped"]:
        print("Skipped  " + ", ".join(report["skipped"]))
    if report["missing"]:
        print("Missing from the answer  " + json.dumps(report["missing"]))
    if "error" in report:
        print("Stopped  " + report["error"])
    print("Verify the suggested checks before relying on the answer.")


def execute(args, cancelled):
    if args.action == "login":
        return providers.login(args.provider)
    if args.action == "status":
        clients = providers.Clients(40, cancelled)
        failed = False
        for name in providers.NATIVE:
            try:
                clients.check_login(name)
                print(name, "plan login detected")
            except panel.Halt:
                print(name, "plan login unconfirmed")
                failed = True
        return int(failed)
    if not 1 <= args.timeout <= 3600 or not 1 <= args.budget_bytes <= 1000000:
        raise panel.Halt("Use 1 to 3600 seconds and 1 to 1000000 prompt bytes")
    task = panel.read_file(args.task_file, args.budget_bytes) if args.task_file else args.task
    data = panel.task_input(task, args.file, args.budget_bytes)
    draft = panel.reuse_draft(args.reuse, data, args.agent[0]) if args.reuse else None
    report = panel.plan(data, args.agent, args.if_disputed, args.budget_bytes, draft, args.require)
    if not args.plan:
        output = None
        if args.save:
            fd = os.open(args.save, os.O_EXCL | os.O_CREAT | os.O_WRONLY, 0o600)
            output = os.fdopen(fd, "w")
        try:
            clients = providers.Clients(args.timeout, cancelled)
            if not draft:
                clients.prepare(args.agent)
            panel.work(report, data, clients.send, draft)
        except (panel.Halt, OSError, UnicodeError) as exc:
            report.update(state="incomplete", error=str(exc))
        finally:
            if output:
                with output:
                    json.dump(report, output, indent=2)
                    output.write("\n")
    if args.json:
        print(json.dumps(report, ensure_ascii=True))
    else:
        report["input_files"] = [for_terminal(x) for x in report["input_files"]]
        if "error" in report:
            report["error"] = for_terminal(report["error"])
        for call in report["calls"]:
            if "reply" in call:
                call["reply"] = {k: for_terminal(v) for k, v in call["reply"].items()}
        display(report)
    return {"agreement": 0, "plan": 0, "needs_review": 5, "incomplete": 4}[report["state"]]


def main(argv=None):
    args = parser().parse_args(argv)
    cancelled = []
    if args.action != "login":
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda number, frame: cancelled.append(number))
    try:
        code = execute(args, cancelled)
    except (panel.Halt, OSError, UnicodeError) as exc:
        print(for_terminal(str(exc)), file=sys.stderr)
        code = 2
    return 128 + cancelled[0] if cancelled else code
