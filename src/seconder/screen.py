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


COLORS = {
    "0": "38;2;243;239;251", "2": "38;2;180;174;199",
    "36": "38;2;195;170;255", "32": "38;2;207;245;126",
    "33": "38;2;255;145;135", "31": "38;2;255;145;135",
    "1;30;46": "1;48;2;57;49;77;38;2;243;239;251",
    "rule": "38;2;104;96;120",
}


def truecolor():
    return os.getenv("COLORTERM") in ("truecolor", "24bit")


def paint(value, code="36"):
    if not rich() or "NO_COLOR" in os.environ:
        return value
    if truecolor():
        if code.startswith("1;") and code[2:] in COLORS:
            code = "1;" + COLORS[code[2:]]
        code = COLORS.get(code, code)
    elif code == "rule":
        code = "2"
    elif code in ("36", "1;36", "1;30;46"):
        code = {"36": "35", "1;36": "1;35", "1;30;46": "1;37;45"}[code]
    return f"\033[{code}m{value}\033[0m"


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
