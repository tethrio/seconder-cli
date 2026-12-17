# SPDX-License-Identifier: MIT
"""Keyboard navigation and a local, read-only diff viewer."""
import os
import re
import select
import shutil
import sys
import termios
import textwrap
import tty
import unicodedata

from . import clipboard, panel, runner
from .sanitize import for_terminal


def clean(value):
    return "".join(c for c in for_terminal(str(value))
                   if c in "\n\t" or unicodedata.category(c) not in ("Cf", "Cs"))


def one(value):
    return " ".join(clean(value).split())


def width():
    return max(22, min(shutil.get_terminal_size().columns - 3, 104))


def rich():
    return sys.stdout.isatty() and os.environ.get("TERM", "") not in ("", "dumb")


def paint(value, code="36"):
    return f"\033[{code}m{value}\033[0m" if rich() and "NO_COLOR" not in os.environ else value


def clear():
    if rich():
        print("\033[2J\033[H", end="")


def header(title, note=""):
    clear()
    print("\n " + paint("  S  ", "1;30;46") + paint("  seconder", "1;36") + "   /   " + paint(one(title), "1"))
    if note:
        print(" " + paint(one(note), "2"))
    print(" " + paint("─" * width(), "2"))


def text(value, code="0"):
    for line in clean(value).expandtabs(4).split("\n"):
        for part in textwrap.wrap(line, width(), replace_whitespace=False, drop_whitespace=False) or [""]:
            print(" " + paint(part, code))


def ask(label):
    return input(" " + paint("› ", "1;36") + label + "  ").strip()


def key():
    if not rich() or not sys.stdin.isatty():
        return ask("Choice").lower() or "enter"
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    sys.stdout.flush()
    try:
        tty.setcbreak(fd, termios.TCSANOW)
        data = os.read(fd, 1)
        if not data or data == b"\x04":
            raise EOFError
        if data == b"\x1b":
            while len(data) < 32 and select.select([fd], [], [], 0.04)[0]:
                data += os.read(fd, 1)
                if len(data) >= 3 and (data[-1:].isalpha() or data.endswith(b"~")):
                    break
        if data.startswith(b"\x1b[<"):
            return data.decode("ascii", "ignore")
        return {b"G": "end", b"\x1b[A": "up", b"\x1b[B": "down", b"\x1b[5~": "pgup", b"\x1b[6~": "pgdn",
                b"\x1b[H": "home", b"\x1b[F": "end", b"\x1b[1~": "home", b"\x1b[4~": "end",
                b"\r": "enter", b"\n": "enter", b"\x1b": "esc", b"\x0f": "transcript",
                b"\x02": "pgup", b"\x06": "pgdn"}.get(data, data.decode("ascii", "ignore").lower())
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


def editor():
    if not rich() or not sys.stdin.isatty():
        return ask("Question"), []
    text("Ctrl+V paste image   Ctrl+U clear   Ctrl+R remove image   Esc back", "2")
    fd = sys.stdin.fileno()
    previous = termios.tcgetattr(fd)
    value, images, pos, notice = "", [], 0, ""
    print("\033[?2004h\n", end="", flush=True)
    try:
        tty.setcbreak(fd, termios.TCSANOW)
        while True:
            span = max(8, width() - 6)
            start = max(0, pos - span + 1)
            line = value.replace("\n", "↵")[start:start + span]
            status = f"{len(images)} images   {len(value)} chars   {notice}"
            print("\r\033[2K " + paint(status[:width()], "2") + "\n\r\033[2K " + paint("› ", "1;36")
                  + line + f"\r\033[{4 + pos - start}G", end="", flush=True)
            ch = os.read(fd, 1)
            notice = ""
            if ch in (b"\r", b"\n"):
                break
            if ch in (b"", b"\x04"):
                raise EOFError
            if ch == b"\x16":
                try:
                    if len(images) == 4:
                        raise panel.Halt("Four images attached")
                    blob = clipboard.image()
                    if blob in images:
                        raise panel.Halt("Already attached")
                    images.append(blob)
                    notice = f"Attached {len(blob):,} bytes"
                except (panel.Halt, OSError) as exc:
                    notice = one(exc)
            elif ch == b"\x12" and images:
                images.pop()
            elif ch == b"\x15":
                value, pos = "", 0
            elif ch in (b"\x08", b"\x7f") and pos:
                value, pos = value[:pos-1] + value[pos:], pos-1
            elif ch == b"\x01":
                pos = 0
            elif ch == b"\x05":
                pos = len(value)
            elif ch == b"\x1b":
                if not select.select([fd], [], [], 0.08)[0]:
                    return "", []
                seq = os.read(fd, 2)
                if seq == b"[D":
                    pos = max(0, pos - 1)
                elif seq == b"[C":
                    pos = min(len(value), pos + 1)
                elif seq == b"[2" and select.select([fd], [], [], 0.1)[0] and os.read(fd, 3) == b"00~":
                    buf = bytearray()
                    while not buf.endswith(b"\x1b[201~"):
                        part = os.read(fd, 1)
                        if not part or len(buf) > 48006:
                            raise panel.Halt("Incomplete paste or text too long")
                        buf.extend(part)
                    pasted = clean(buf[:-6].decode("utf-8", "replace").replace("\r", "\n"))
                    value, pos = value[:pos] + pasted + value[pos:], pos + len(pasted)
            elif ch >= b" " and ch != b"\x7f":
                length = 1 if ch[0] < 128 else 2 if ch[0] < 224 else 3 if ch[0] < 240 else 4
                while len(ch) < length and select.select([fd], [], [], 0.1)[0]:
                    more = os.read(fd, length - len(ch))
                    if not more:
                        break
                    ch += more
                char = clean(ch.decode("utf-8", "replace"))
                value, pos = value[:pos] + char + value[pos:], pos + len(char)
            print("\033[1A", end="")
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, previous)
        print("\033[?2004l")
    return value.strip(), images


def selection(lines, start, stop, soft=()):
    (a, x), (b, y) = sorted((start, stop))
    return "".join(("" if i == a or i in soft else "\n") +
                   line[x if i == a else 0:y + 1 if i == b else None]
                   for i, line in enumerate(lines[a:b+1], a))


def cell_width(char):
    if unicodedata.combining(char):
        return 0
    return 2 if unicodedata.east_asian_width(char) in ("F", "W") else 1


def cell_index(line, col):
    for i, char in enumerate(line):
        col -= cell_width(char)
        if col < 0:
            return i
    return len(line)


def wrap(content, size):
    lines, soft = [], set()
    for line in content.expandtabs(4).split("\n"):
        start = used = 0
        for pos, char in enumerate(line):
            count = cell_width(char)
            if used + count > size:
                lines.append(line[start:pos])
                soft.add(len(lines))
                start, used = pos, 0
            used += count
        lines.append(line[start:])
    return lines, soft


def tint(line):
    if line.startswith(("+", "+++")):
        return "32"
    if line.startswith("-"):
        return "31"
    if line.startswith(("diff ", "@@", "▸ ", "◆ ")):
        return "1;36"
    if line.startswith(("REVISE", "UNSURE", "Stopped")):
        return "33"
    return "0"


def pager(title, content, bottom=False):
    content = clean(content)
    if not rich() or not sys.stdin.isatty():
        text(content)
        return
    print("\033[?1049h\033[?1002h\033[?1006h", end="")
    try:
        top = len(content) if bottom else 0
        query = notice = ""
        anchor = cursor = None
        last_size = None
        while True:
            size = width()
            page = max(1, shutil.get_terminal_size().lines - 5)
            if size != last_size:
                lines, soft = wrap(content, size)
                last_size = size
                anchor = cursor = None
            end = max(0, len(lines) - page)
            top = min(end, max(0, top))
            clear()
            print(" " + paint(one(title)[:size], "1;36"))
            print(" " + paint(f"{top+1}–{min(top+page, len(lines))} of {len(lines)}", "2"))
            for i, line in enumerate(lines[top:top + page], top):
                match = query and query in line.casefold()
                if anchor and cursor and min(anchor[0], cursor[0]) <= i <= max(anchor[0], cursor[0]):
                    (a, x), (b, y) = sorted((anchor, cursor))
                    left, right = x if i == a else 0, y + 1 if i == b else len(line)
                    print(" " + line[:left] + paint(line[left:right], "7") + line[right:])
                else:
                    print(" " + paint(line, "7" if match else tint(line)))
            print(f"\033[{page + 4};1H " + paint((notice or "↑↓  PgUp/PgDn  g/G  / Find  n Next  Drag to copy  q Back")[:size],
                                                  "1;36" if notice else "2"))
            cmd = key()
            notice = ""
            mouse = re.fullmatch(r"\x1b\[<(\d+);(\d+);(\d+)([Mm])", cmd)
            if mouse:
                button, x, y = map(int, mouse.groups()[:3])
                if button in (64, 65):
                    top += 3 if button == 65 else -3
                elif button in (0, 32) and 3 <= y < 3 + page and top + y - 3 < len(lines):
                    i = top + y - 3
                    cursor = (i, cell_index(lines[i], max(0, x - 2)))
                    if mouse[4] == "M" and button == 0:
                        anchor = cursor
                    elif mouse[4] == "m" and anchor:
                        value = selection(lines, anchor, cursor, soft)
                        if value and cursor != anchor:
                            try:
                                notice = clipboard.copy(value)
                            except panel.Halt as exc:
                                notice = one(exc)
                        anchor = cursor = None
                continue
            if cmd in ("esc", "q", "transcript", "enter"):
                return
            if cmd in ("g", "home"):
                top = 0
            elif cmd == "end":
                top = end
            elif cmd in ("n", "/"):
                if cmd == "/":
                    query = ask("Find").casefold()
                if query:
                    top = next((i % len(lines) for i in range(top + 1, top + 1 + len(lines))
                                if query in lines[i % len(lines)].casefold()), top)
            else:
                top += {"up": -1, "k": -1, "down": 1, "j": 1, "pgup": -page, "b": -page,
                        "pgdn": page, " ": page}.get(cmd, 0)
    finally:
        print("\033[?1006l\033[?1002l\033[?1049l", end="", flush=True)


def changes():
    git = shutil.which("git")
    if not git:
        raise panel.Halt("Install Git to view changes")
    folder = os.getcwd()
    env = {"PATH": "/usr/bin:/bin", "HOME": os.path.expanduser("~"), "GIT_OPTIONAL_LOCKS": "0",
           "GIT_TERMINAL_PROMPT": "0"}

    def capture(*args):
        cmd = [git, "-c", "core.fsmonitor=false", "--no-pager", *args]
        result = runner.run(cmd, b"", env, folder, runner.Limits(10, 262144, 2000000, 32768), [])
        if result.reason == runner.OVERSIZE:
            return "Diff exceeds the viewer limit. Inspect this change in Git."
        if result.reason != runner.EXIT or result.exit_status:
            raise panel.Halt("Open Seconder inside a readable Git project to inspect changes.")
        return b"\n".join(result.lines).decode("utf-8", "replace").strip("\n")

    status = capture("status", "--short", "--untracked-files=normal")
    flags = ["--no-color", "--no-ext-diff", "--no-textconv", "--ignore-submodules=all"]
    return "\n".join([folder, "Local Git changes from all sources. Never sent to providers.",
                      "", status or "Working tree clean", "", "◆ Staged",
                      capture("diff", "--cached", *flags) or "No staged changes", "", "◆ Unstaged",
                      capture("diff", *flags) or "No unstaged changes",
                      "", "Untracked files appear by name only."])
