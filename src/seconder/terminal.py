# SPDX-License-Identifier: MIT
"""Interactive Seconder terminal."""
from datetime import datetime
import json
import os
import signal
import sys
import shutil

from . import __version__, clipboard, limits, panel, sessions, setup
from .composer import Draft, compose
from .picker import Back, choose
from .screen import ask, changes, clean, header, key, one, pager, paint, text, width

STATES = {"draft": "Draft", "waiting_for_reply": "Reply needed", "incomplete": "Interrupted",
          "needs_review": "Check answer", "agreement": "Agreed"}


def team(people):
    for i, item in enumerate(people):
        who, model, effort = item["provider"], item["model"] or "default", item["effort"]
        role = "Review" if i else "Answer"
        mode = "manual" if who in sessions.MANUAL else "automatic"
        detail = "thinking off" if who == "ollama" else effort + " effort"
        text(f"{role}   {setup.LABEL[who]}  ·  {one(model)}  ·  {detail}  ·  {mode}")


def transcript(obj, latest=False):
    parts = []
    for i, turn in enumerate(obj["turns"], 1):
        if latest and i < len(obj["turns"]):
            continue
        parts.extend([f"◆ Turn {i}   /   You", clean(turn["question"])])
        if turn["context"]:
            parts.append("Included the previous question and replies.")
        for name in turn.get("images", []):
            parts.append("Image   " + one(name))
        result = turn["report"] or {}
        for call in result.get("calls", []):
            if "reply" not in call:
                continue
            parts.extend(["", "▸ " + call["role"].upper() + "    " + one(call["agent"])])
            reply = call["reply"]
            for field in ("answer", "verdict", "reason", "correction", "check"):
                if reply.get(field):
                    label = "" if field in ("answer", "verdict") else field.capitalize() + "   "
                    value = reply[field].upper() if field == "verdict" else reply[field]
                    parts.append(label + clean(value))
            usage = call.get("usage")
            if usage:
                parts.append(f"Tokens   {usage['input']} in   {usage['output']} out")
        if result.get("error"):
            parts.append("Stopped   " + one(result["error"]))
        parts.extend(["", STATES[result.get("state", "draft")], ""])
    return "\n".join(parts)


def confirm(people, question, count, prior=False):
    body = ["seconder  /  Review before sending", lineup(people), "", "❯ " + question, ""]
    if count:
        body.append(f"{count} image(s) for every selected agent. Check vision support. Attach manually for web clients.")
    if prior:
        body.append("Includes the previous question and all its replies. Earlier images stay local.")
    body.extend(["Private history on this computer   ·   " + str(sessions.home()),
                 "Automatic agents may use plan allowances."])
    reply = Draft()
    action = compose("\n".join(body), reply, "Send and save? [y/N]",
                     "Review   Y then Enter to send   Esc Edit", images=False)
    return action == "submit" and reply.value.strip().lower() == "y"


def meters(people, records):
    for who in dict.fromkeys(person["provider"] for person in people):
        record = records.get(who, {})
        amount = limits.level(record)
        color = "1;31" if amount >= 100 else "1;33" if amount >= 80 else "2"
        text(f"{setup.LABEL[who]:<9}  {limits.status(who, record)}", color)


def update_usage(obj):
    records = obj["usage"].copy()
    names = list(dict.fromkeys(p["provider"] for p in obj["people"]))
    refreshed = "codex" in names and limits.refresh(records)
    if refreshed:
        with sessions.locked(obj):
            obj["usage"] = records
            sessions.save(obj)
    choices = {}
    for name in names:
        record = records.get(name, {})
        value = limits.level(record)
        used = f"{value:g}%" if value >= 0 else "--"
        source = "Live" if name == "codex" and refreshed else record.get("source", "Manual")
        status = "LIMIT" if value >= 100 else "WARNING" if value >= 80 else "OK" if value >= 0 else "Unknown"
        if name == "ollama":
            source, status = "Local", "No plan quota"
        choices[name] = f"{setup.LABEL[name]:<20}{used:<9}{source:<14}{status}"
    label = "Provider            Used     Source        Status"
    paused = any(limits.level(records.get(n, {})) >= 100 for n in names)
    hint = "Review paused. Resume after reset." if paused else "Alerts at 80%   ·   Pause at 100%"
    name = choose("Plan usage", one(obj["title"]) + "\n\n  " + label, choices, note=hint)
    if name == "ollama":
        return
    reading = Draft()
    description = "seconder  /  " + setup.LABEL[name] + "\n\n" + limits.status(name, records.get(name, {}))
    if compose(description, reading, "Percent used [0–100] or clear",
               "Update usage   Enter Save   Esc Back", images=False) == "back":
        return
    raw = reading.value.strip().lower()
    if not raw:
        return
    if raw == "clear":
        records.pop(name, None)
    elif raw.isascii() and raw.isdigit() and len(raw) <= 3:
        when = ask("Local reset YYYY-MM-DD HH:MM   Enter Unknown")
        try:
            reset = int(datetime.strptime(when, "%Y-%m-%d %H:%M").timestamp()) if when else None
        except (ValueError, OverflowError) as exc:
            raise panel.Halt("Use a valid local date and time") from exc
        records[name] = limits.manual(int(raw), reset)
    else:
        raise panel.Halt("Enter an integer from 0 to 100")
    with sessions.locked(obj):
        obj["usage"] = records
        sessions.save(obj)


def advance(obj, **kwargs):
    cancelled = []
    prior = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        for sig in prior:
            signal.signal(sig, lambda number, frame: cancelled.append(number))
        text("Preparing requests. Ctrl+C stops the run.", "2")
        sessions.run(obj, cancelled, progress=lambda name: print(" " + paint("Working   " + one(name)), flush=True),
                     notify=lambda records: meters(obj["people"], records), **kwargs)
    finally:
        for sig, handler in prior.items():
            signal.signal(sig, handler)
    if cancelled:
        raise KeyboardInterrupt


def lineup(people):
    labels = []
    for item in people:
        name = item["provider"]
        kind = "manual" if name in sessions.MANUAL else "local" if name == "ollama" else item["effort"] + " effort"
        model = "  ·  " + one(item["model"]) if item["model"] else ""
        labels.append(setup.LABEL[name] + model + "  ·  " + kind)
    return "     →     ".join(labels)


def start():
    people = setup.wizard()
    if not people:
        return None
    usage = {}
    if any(item["provider"] == "codex" for item in people):
        limits.refresh(usage)
    body = ["seconder  /  New question", lineup(people), ""]
    for name in dict.fromkeys(p["provider"] for p in people):
        body.append(setup.LABEL[name] + "   " + limits.status(name, usage.get(name, {})))
    body.extend(["", "Type your question below. Review the recipients before sending."])
    draft = Draft()
    while True:
        cmd = compose("\n".join(body), draft, "Ctrl+V paste image   Ctrl+R remove image",
                      "New question   Enter Review   Esc Back")
        if cmd == "back":
            return None
        question = draft.value.strip()
        if question and confirm(people, question, len(draft.images)):
            obj = sessions.new(people, question, draft.images, usage)
            advance(obj)
            return obj


def respond(obj):
    turn = obj["turns"][-1]
    reply = None
    if turn.get("pending"):
        path = sessions.private(sessions.request_path(obj), False)
        body = "seconder  /  Manual request\n\n" + panel.read_file(path, 100000)
        draft = Draft()
        if compose(body, draft, "Reply JSON or file path", "Manual reply   Enter Review   Esc Back",
                   images=False) == "back":
            return
        value = draft.value.strip()
        if not value:
            return
        reply = value if value.startswith("{") else panel.read_file(os.path.expanduser(value), 32768)
    if ask("Continue with the remaining agents? [y/N]").lower() == "y":
        advance(obj, reply=reply)


def conversation(obj):
    parts = ["seconder  /  " + one(obj["title"]), lineup(obj["people"])]
    for turn in obj["turns"]:
        parts.extend(["", "❯ " + clean(turn["question"])])
        for name in turn.get("images", []):
            parts.append("Image   " + one(name))
        result = turn["report"] or {}
        for call in result.get("calls", []):
            if "reply" not in call:
                continue
            reply = call["reply"]
            agent = call["agent"].removeprefix("manual:").partition(":")[0]
            role = "Answer" if call["role"] == "answer" else "Review"
            parts.extend(["", "● " + setup.LABEL.get(agent, agent) + "   " + role])
            if "answer" in reply:
                parts.append(reply["answer"])
            else:
                parts.append(reply["verdict"].upper() + "   " + reply["reason"])
                if reply["correction"]:
                    parts.append(reply["correction"])
            parts.append("Check   " + reply["check"])
        if result.get("error"):
            parts.append("Stopped   " + one(result["error"]))
    if sessions.state(obj) == "waiting_for_reply":
        who = obj["turns"][-1]["report"]["calls"][-1]["agent"].removeprefix("manual:")
        parts.extend(["", f"Waiting for {setup.LABEL.get(who, who)}. C copies the request. Attach images separately.",
                      str(sessions.request_path(obj))])
        parts.extend(str(sessions.directory(obj["id"]) / path) for path in obj["turns"][-1].get("images", []))
    return "\n".join(parts)


def summary(obj):
    state = sessions.state(obj)
    replies = [c["reply"] for c in (obj["turns"][-1]["report"] or {}).get("calls", []) if "reply" in c]
    dissent = sum(r.get("verdict") in ("revise", "unsure") for r in replies)
    result = f"{dissent} objection" + ("s" if dissent != 1 else "") if dissent else STATES[state]
    warnings = [f"{setup.LABEL[name]} {limits.level(record):g}% used"
                for name, record in obj["usage"].items() if limits.level(record) >= 80]
    if warnings:
        return ("LIMIT   " if any(limits.level(r) >= 100 for r in obj["usage"].values()) else "WARNING   ") + "  ·  ".join(warnings)
    return f"✻ {len(replies)} " + ("reply" if len(replies) == 1 else "replies") + "  ·  " + result


def footer(draft):
    label = "Last turn included" if draft.include else "New question only"
    return label + "   Shift+Tab Change   Ctrl+V Image   Esc Actions"


def detail(obj):
    draft = Draft()
    while True:
        state = sessions.state(obj)
        done = state in sessions.DONE
        action = "R Reply   C Copy" if state == "waiting_for_reply" else "R Retry"
        hint = action + "   S Sign in   U Usage   D Diff   B Sessions   Q Quit"
        cmd = compose(conversation(obj), draft, summary(obj), footer if done else hint,
                      chat=True, actions=not done)
        try:
            if cmd in ("b", "back"):
                return
            if cmd == "q":
                raise SystemExit(0)
            if cmd == "t":
                pager("Transcript   /   " + obj["id"], transcript(obj), bottom=True)
            elif cmd == "c" and state == "waiting_for_reply":
                path = sessions.private(sessions.request_path(obj), False)
                draft.notice = clipboard.copy(panel.read_file(path, 100000))
            elif cmd == "d":
                pager("Working tree   /   Read only", changes())
            elif cmd == "u":
                update_usage(obj)
            elif cmd == "s":
                setup.account_menu(obj["people"])
                draft.notice = "Provider setup complete"
            elif cmd == "e":
                title = one(ask("Session title"))[:80]
                if title:
                    with sessions.locked(obj):
                        obj["title"] = title
                        sessions.save(obj)
            elif cmd == "submit" and done and draft.value.strip():
                turn = sessions.follow(obj, draft.value, draft.include)
                if confirm(obj["people"], turn["question"], len(draft.images), draft.include):
                    advance(obj, next_turn=turn, images=draft.images)
                    draft = Draft()
            elif cmd == "r" and not done:
                respond(obj)
        except Back:
            continue
        except (panel.Halt, OSError, UnicodeError) as exc:
            draft.notice = one(exc)
            obj = sessions.read(obj["id"])


def row(item):
    stamp = datetime.fromtimestamp(item["updated"] / 1e9).strftime("%d %b %H:%M")
    return f"{item['id']}  {stamp}   {STATES[item['state']]:<13}  {one(item['title'])}"


def browse():
    query, index = "", 0
    while True:
        rows, skipped = sessions.catalog(query)
        header("Sessions", f"v{__version__}   ·   Local history    /    {len(rows)} sessions")
        text("N New session    S Sign in    / Search    D Git diff    Q Quit", "1;36")
        text("Codex   ·   Claude   ·   Gemini   ·   Grok   ·   Ollama   ·   More providers", "2")
        if query:
            text("Search   " + one(query))
        if skipped:
            text(f"{skipped} unreadable session(s) skipped", "33")
        print()
        if not rows:
            text("No matches. Press / to change the search." if query else "Press N to ask your first question.")
        else:
            index = min(len(rows)-1, max(0, index))
            height = max(1, shutil.get_terminal_size().lines - 15)
            first = index // height * height
            for i, item in enumerate(rows[first:first+height], first):
                label = row(item) if width() > 54 else one(item["title"])
                marker = "› " if i == index else "  "
                text((marker + label)[:width()], "1;30;46" if i == index else "0")
            print()
            text("   →   ".join(rows[index]["agents"]), "2")
            text("↑↓ Select    Enter Open    Ctrl+O Transcript", "2")
        cmd = key()
        if cmd in ("q", "esc"):
            return None
        if cmd == "n" or (not rows and cmd == "enter"):
            return start()
        if cmd == "s":
            try:
                setup.account_menu()
            except Back:
                pass
        if cmd == "/":
            query, index = ask("Search title or ID"), 0
        elif cmd == "d":
            pager("Working tree   /   Read only", changes())
        elif rows and cmd in ("enter", "t", "transcript"):
            obj = sessions.read(rows[index]["id"])
            if cmd == "enter":
                return obj
            pager("Transcript   /   " + obj["id"], transcript(obj), bottom=True)
        elif rows:
            index += {"down": 1, "up": -1, "j": 1, "k": -1, "pgdn": height, "pgup": -height,
                      "home": -index, "end": len(rows)}.get(cmd, 0)


def open_app(args):
    if args.action == "signin":
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            raise panel.Halt("Use a terminal to choose a provider")
        try:
            setup.account_menu()
        except Back:
            return 0
        return 0
    if args.action == "usage":
        records = {}
        limits.refresh(records)
        meters([{"provider": name} for name in setup.LABEL], records)
        return 0
    if args.action == "sessions":
        rows, skipped = sessions.catalog(args.search)
        if args.json:
            print(json.dumps({"sessions": rows, "skipped": skipped}))
        else:
            for item in rows:
                print(row(item))
            if not rows:
                print("No matching sessions. Run seconder to begin.")
            if skipped:
                print(f"{skipped} unreadable session(s) skipped", file=sys.stderr)
        return 0
    obj = None
    if args.latest or (args.action == "resume" and (args.id or args.last)):
        obj = sessions.find(getattr(args, "id", None))
    if args.action == "resume" and args.show:
        if not obj:
            raise panel.Halt("Choose a session ID or --last for --show")
        print(transcript(obj))
        return 0
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise panel.Halt("Use a terminal, 'seconder sessions' or 'seconder resume --last --show'")
    first = args.action is None and not obj and not sessions.catalog()[0]
    while True:
        try:
            if first:
                first = False
                obj = start()
            elif not obj:
                obj = browse()
            if obj:
                detail(obj)
                obj = None
            elif not first:
                return 0
        except (panel.Halt, OSError, UnicodeError) as exc:
            text(one(exc), "33")
            ask("Enter to return to sessions")
            obj = None
