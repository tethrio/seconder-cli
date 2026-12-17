# SPDX-License-Identifier: MIT
"""Interactive Seconder terminal."""
from datetime import datetime
import json
import os
import signal
import sys
import shutil

from . import __version__, clipboard, limits, panel, sessions, setup
from .screen import ask, changes, clean, editor, header, key, one, pager, paint, text, width

STATES = {"draft": "Draft", "waiting_for_reply": "Reply needed", "incomplete": "Interrupted",
          "needs_review": "Check answer", "agreement": "Agreed"}


def team(people):
    for i, item in enumerate(people):
        who, model, effort = item["provider"], item["model"] or "default", item["effort"]
        role = "Review" if i else "Answer"
        mode = "manual" if who in sessions.SITES else "automatic"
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
    header("Review before sending", "Private history on this computer   ·   " + str(sessions.home()))
    team(people)
    print()
    text(question, "1")
    if count:
        text(f"{count} image(s) for every selected agent. Check vision support. Attach manually for web clients.", "33")
    if prior:
        text("Includes the previous question and all its replies. Earlier images stay local.", "33")
    text("Saves the question, attachments and replies locally. Automatic agents may use plan allowances.", "2")
    return ask("Send and save? [y/N]").lower() == "y"


def meters(people, records):
    for who in dict.fromkeys(person["provider"] for person in people):
        record = records.get(who, {})
        amount = limits.level(record)
        color = "1;31" if amount >= 100 else "1;33" if amount >= 80 else "2"
        text(f"{setup.LABEL[who]:<9}  {limits.status(who, record)}", color)


def update_usage(obj):
    header("Plan usage", "Local reset times   ·   warning at 80%   ·   pause at 100%")
    records = obj["usage"].copy()
    people = obj["people"]
    names = [person["provider"] for person in people if person["provider"] != "ollama"]
    if "codex" in names and not limits.refresh(records):
        text("Codex refresh unavailable. Previous readings may be stale.", "33")
    meters(people, records)
    if names:
        text("Enter a provider name to record usage for this session. Use the official client's usage screen.")
        name = ask("Provider   Enter Done").lower()
        if name:
            if name not in names:
                raise panel.Halt("Choose a provider from this session")
            raw = ask("Percent used [0–100] or clear").lower()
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


def start():
    people = setup.wizard()
    if not people:
        return None
    header("New question", "Paste text or attach an image")
    team(people)
    usage = {}
    if any(item["provider"] == "codex" for item in people):
        limits.refresh(usage)
    meters(people, usage)
    print()
    question, images = editor()
    if not question or not confirm(people, question, len(images)):
        return None
    obj = sessions.new(people, question, images, usage)
    advance(obj)
    return obj


def respond(obj):
    turn = obj["turns"][-1]
    reply = None
    if turn.get("pending"):
        path = sessions.request_path(obj)
        pager("Manual request   /   Drag to copy", panel.read_file(path, 100000))
        value = ask("Reply JSON or file path   Enter Back")
        if not value:
            return
        reply = value if value.startswith("{") else panel.read_file(os.path.expanduser(value), 32768)
    if ask("Continue with the remaining agents? [y/N]").lower() == "y":
        advance(obj, reply=reply)


def more(obj):
    header("Follow-up", one(obj["title"]))
    question, images = editor()
    if not question:
        return
    include = ask("Include previous question and replies? [Y/n]").lower() in ("", "y")
    turn = sessions.follow(obj, question, include)
    if confirm(obj["people"], question, len(images), include):
        advance(obj, next_turn=turn, images=images)


def detail(obj):
    notice = ""
    while True:
        state = sessions.state(obj)
        header(obj["title"], f"{obj['id']}    ·    {len(obj['turns'])} turns    ·    {STATES[state]}")
        team(obj["people"])
        meters(obj["people"], obj["usage"])
        print()
        body = transcript(obj, latest=True).splitlines()
        limit = max(4, shutil.get_terminal_size().lines - len(obj["people"]) - 15)
        for line in body[:limit]:
            text(line, "1;36" if line.startswith(("▸", "◆")) else "0")
        if len(body) > limit:
            text("…   Ctrl+O opens the full transcript", "2")
        if state == "waiting_for_reply":
            turn = obj["turns"][-1]
            name = turn["report"]["calls"][-1]["agent"]
            text(f"Waiting for {name}. C copies the request. Attach listed images separately.", "33")
            text(sessions.request_path(obj))
            for path in turn.get("images", []):
                text(sessions.directory(obj["id"]) / path)
        if state in sessions.DONE:
            text("Verify the checks. Suggested changes have not been applied.", "2")
        action = "F Follow up" if state in sessions.DONE else "R Reply" if state == "waiting_for_reply" else "R Retry"
        print()
        text(action + "    Ctrl+O Transcript    D Git diff    E Rename", "1;36")
        text("U Usage & alerts    B Sessions    Q Quit", "2")
        if notice:
            text(notice, "1;36")
            notice = ""
        cmd = key()
        if cmd in ("b", "esc"):
            return
        if cmd == "q":
            raise SystemExit(0)
        if cmd in ("transcript", "t", "enter", "pgup"):
            pager("Transcript   /   " + obj["id"], transcript(obj), bottom=True)
        elif cmd == "c" and state == "waiting_for_reply":
            try:
                path = sessions.private(sessions.request_path(obj), False)
                notice = clipboard.copy(panel.read_file(path, 100000))
            except panel.Halt as exc:
                notice = one(exc)
        elif cmd == "d":
            pager("Working tree   /   Read only", changes())
        elif cmd == "u":
            update_usage(obj)
        elif cmd == "e":
            title = one(ask("Session title"))[:80]
            if title:
                with sessions.locked(obj):
                    obj["title"] = title
                    sessions.save(obj)
        elif cmd == "f" and state in sessions.DONE:
            more(obj)
        elif cmd == "r" and state not in sessions.DONE:
            respond(obj)


def row(item):
    stamp = datetime.fromtimestamp(item["updated"] / 1e9).strftime("%d %b %H:%M")
    return f"{item['id']}  {stamp}   {STATES[item['state']]:<13}  {one(item['title'])}"


def browse():
    query, index = "", 0
    while True:
        rows, skipped = sessions.catalog(query)
        header("Sessions", f"v{__version__}   ·   Local history    /    {len(rows)} sessions")
        text("N New session    / Search    D Git diff    Q Quit", "1;36")
        text("Codex   ·   Claude   ·   Gemini   ·   Grok   ·   Ollama", "2")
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
