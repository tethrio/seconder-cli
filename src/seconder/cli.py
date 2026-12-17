# SPDX-License-Identifier: MIT
import argparse
import json
import os
import signal
import sys

from . import __version__, exchange, panel, providers
from .sanitize import for_terminal


def parser():
    p = argparse.ArgumentParser(prog="seconder", description="One task, independent second opinions.")
    p.add_argument("--version", action="version", version=__version__)
    actions = p.add_subparsers(dest="action")
    p.add_argument("-c", "--continue", dest="latest", action="store_true", help="open the last session")
    sessions = actions.add_parser("sessions", help="list saved interactive sessions offline")
    sessions.add_argument("--search", default="", help="filter titles and session IDs")
    sessions.add_argument("--json", action="store_true")
    resume = actions.add_parser("resume", help="open a saved session or choose from recent sessions")
    which = resume.add_mutually_exclusive_group()
    which.add_argument("id", nargs="?", help="session ID or unique prefix")
    which.add_argument("--last", action="store_true", help="use the most recently updated session")
    resume.add_argument("--show", action="store_true", help="print the transcript and exit")
    actions.add_parser("status", help="check Codex sign-in without showing account details")
    actions.add_parser("signin", help="choose a provider and open its sign-in options")
    actions.add_parser("usage", help="check Codex plan windows without sending a task")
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
    ask.add_argument("--compact", action="store_true", help="shorten automatic prompts and share identical file text once")
    previous = ask.add_mutually_exclusive_group()
    previous.add_argument("--reuse", metavar="FILE", help="reuse a matching draft from your own report")
    previous.add_argument("--resume", metavar="FILE", help="reuse completed automatic responses in order")
    ask.add_argument("--handoff", metavar="DIR", help="private directory for a manual participant")
    ask.add_argument("--reply", metavar="FILE", help="continue the same handoff with a JSON reply")
    ask.add_argument("--json", action="store_true", help="machine-readable output")
    return p


def display(report):
    print("Agents   " + ", ".join(report["agents"]))
    print("Files    " + (", ".join(report["input_files"]) or "none"))
    print(f"Budget   {report['budget_bytes']} prompt bytes")
    if report["conditional"]:
        print("Only on disagreement or uncertainty   " + report["conditional"])
    if report["resumed"]:
        print(f"Reusing {report['resumed']} saved replies. Authorship is unverified.")
    elif report["reused_draft"]:
        print("Imported the first answer from your file. Authorship is unverified.")
    if report["required"]:
        print("Required terms  " + json.dumps(report["required"]))
    if report["state"] == "plan":
        print(f"Minimum  {report['min_bytes']} prompt bytes for remaining requests")
        print("Plan only. No provider contacted.")
        return
    for call in report["calls"]:
        print(f"\n{call['role'].upper()}   {call['agent']}")
        for k, v in call.get("reply", {}).items():
            if v:
                print(f"{k.capitalize():12} {v}")
        if call.get("reused"):
            print("Saved reply. No new request.")
        else:
            print("Tokens       " + (", ".join(f"{k} {v}" for k, v in call["usage"].items())
                                        if call["usage"] else "unknown"))
    requests = sum(1 for c in report["calls"] if not (c.get("reused") or c.get("restored") or c.get("manual")))
    print(f"\n{report['state']}   {requests} new automatic requests, {report['submitted_bytes']} task prompt bytes")
    if report["state"] == "waiting_for_reply":
        print("Inspect request.txt in your handoff directory. Repeat the command with --reply FILE.")
    if any(c.get("manual") and c.get("reply") for c in report["calls"]):
        print("The manual reply is user-supplied. Authorship and token counts are unverified.")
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
    saved, pins = [], {}
    draft = None
    if args.resume:
        saved, pins = panel.resume_calls(args.resume, data, args.agent, args.require, args.compact)
        draft = saved[0]["reply"]
    elif args.reuse:
        draft = panel.reuse_draft(args.reuse, data, args.agent[0], args.compact)
    report = panel.plan(data, args.agent, args.if_disputed, args.budget_bytes, draft, args.require,
                        compact=args.compact, resumed=len(saved))
    manual = any(name.startswith("manual:") for name in report["agents"])
    if (args.reply and not args.handoff) or (args.handoff and not manual):
        raise panel.Halt("Use --handoff with a manual participant and --reply only to continue")
    if draft and args.agent[0].startswith("manual:"):
        raise panel.Halt("Use --reply with a manual author")
    if manual and not args.plan and not args.handoff:
        raise panel.Halt("Choose --handoff DIR for the manual participant")
    if not args.plan:
        step = exchange.Exchange(report, args.handoff, args.reply, draft) if manual else None
        output = None
        if args.save:
            fd = os.open(args.save, os.O_EXCL | os.O_CREAT | os.O_WRONLY, 0o600)
            output = os.fdopen(fd, "w")
        clients = providers.Clients(args.timeout, cancelled)
        clients.pins.update(pins)
        try:
            if not draft and not args.reply and (not step or step.index):
                clients.prepare(args.agent[:step.index] if step else args.agent)
            panel.work(report, data, clients.send, draft, step, saved)
        except exchange.Pending:
            pass
        except (panel.Halt, OSError, UnicodeError, ValueError, RecursionError) as exc:
            report.update(state="incomplete", error=str(exc))
        finally:
            if not manual and not args.if_disputed:
                report["local_models"] = clients.pins
                report["checkpoint_sha256"] = panel.fingerprint(report)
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
    return {"agreement": 0, "plan": 0, "needs_review": 5, "incomplete": 4,
            "waiting_for_reply": 6}[report["state"]]


def main(argv=None):
    args = parser().parse_args(argv)
    cancelled = []
    try:
        if args.latest and args.action:
            raise panel.Halt("Use seconder --continue alone")
        if args.action in (None, "sessions", "resume", "usage", "signin"):
            from . import terminal
            return terminal.open_app(args)
        if args.action != "login":
            for sig in (signal.SIGINT, signal.SIGTERM):
                signal.signal(sig, lambda number, frame: cancelled.append(number))
        code = execute(args, cancelled)
    except (KeyboardInterrupt, EOFError):
        print()
        return 130
    except (panel.Halt, OSError, UnicodeError) as exc:
        print(for_terminal(str(exc)), file=sys.stderr)
        code = 2
    return 128 + cancelled[0] if cancelled else code
