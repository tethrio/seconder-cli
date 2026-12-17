# SPDX-License-Identifier: MIT
"""Keyboard and mouse selection on a terminal character grid."""
import re
import select
import shutil
import sys
import termios
import tty

from . import panel
from .composer import clipped, draw, read_event, styled
from .screen import ask, cell_width, clean, one, paint, rich


class Back(Exception):
    pass


def move(event, index, count, height):
    if event in (b"\033[H", b"\033OH"):
        return 0
    if event in (b"\033[F", b"\033OF"):
        return count - 1
    step = {b"\033[A": -1, b"\033OA": -1, b"k": -1, b"\033[Z": -1,
            b"\033[B": 1, b"\033OB": 1, b"j": 1, b"\t": 1,
            b"\033[5~": -height, b"\033[6~": height}.get(event, 0)
    return max(0, min(index + step, count - 1))


def choose(title, description, options, *, initial=None, extra_local=False, note=""):
    """A list of initial keys enables ordered multiple selection."""
    if not options:
        raise panel.Halt("No choices available")
    multiple = initial is not None
    selected = list(initial or [])
    if not rich() or not sys.stdin.isatty():
        print(title, description, *[f"{k}   {v}" for k, v in options.items()], sep="\n")
        answer = ask("Type names in order" if multiple else "Choice")
        if not answer:
            return selected if multiple else next(iter(options))
        keys = answer.split() if multiple else [answer]
        if any(k not in options for k in keys):
            raise panel.Halt("Choose a listed name")
        return keys if multiple else keys[0]

    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    before, last, index, message = [], None, 0, ""
    try:
        tty.setcbreak(fd, termios.TCSANOW)
        print("\033[?1000h\033[?1006h", end="")
        while True:
            size = shutil.get_terminal_size()
            if size != last:
                before, last = [], size
            columns, height = size
            room = max(1, columns - 3)
            choices = dict(options)
            if extra_local and "ollama" in selected:
                items = list(options.items())
                items.insert(list(options).index("ollama") + 1, ("local2", "Ollama               Second model"))
                choices = dict(items)
            keys = list(choices)
            index = min(index, len(keys)-1)
            prefix = ["seconder  /  " + one(title), "", *clean(description).splitlines(), ""]
            if height < len(prefix) + 9:
                prefix = [prefix[0], *prefix[2:-1]][:max(1, height - 6 - min(5, len(keys)))]
            rows = ["  " + styled(clipped(line, room)) for line in prefix]
            start = len(rows)
            page = max(1, min(len(keys), height - start - 6))
            first = max(0, min(index - page // 2, len(keys) - page))
            for i in range(first, first + page):
                key = keys[i]
                focus, on = i == index, keys[i] in selected
                mark = ("[✓]  " if on else "[ ]  ") if multiple else ""
                role = ""
                if multiple and on:
                    role = "Author" if key == selected[0] else "Reviewer"
                label = one(choices[key]) if "\n" in choices[key] else clean(choices[key])
                if role and room < 48:
                    label = label.split("  ")[0]
                if role:
                    label = f"{label:<{min(32, max(10, room-19))}}  {role}"
                line = clipped(("❯ " if focus else "  ") + mark + label, room)
                if focus:
                    line = paint(line + " " * max(0, room - sum(map(cell_width, line))), "1;30;46")
                elif on:
                    line = line.replace("[✓]", paint("[✓]", "1;32"), 1)
                rows.append("  " + line)
            if len(rows) < height - 4:
                if len(rows) < height - 6:
                    rows.append("")
                more = f"{first+1}–{first+page} / {len(keys)}   " if len(keys) > page else ""
                rows.append("  " + paint(clipped(more + one(note), room), "2"))
            rows.extend([""] * max(0, height - len(rows) - 4))
            if multiple:
                summary = "  →  ".join(choices[k].split("  ")[0] for k in selected) or "Choose an author"
                hint = "↑↓ Move   Space Select   Enter Continue   Esc Back"
                if columns < 53:
                    hint = "↑↓ Move  Space Select  Enter OK"
                if columns >= 75:
                    hint += "   A Author   ⌫ Clear"
            else:
                summary = one(choices[keys[index]])
                hint = "↑↓ Move   Enter Select   Esc Back"
            rule = paint("─" * columns, "rule")
            mark = "✓  " if multiple and len(selected) > 1 else "❯  "
            rows.extend([rule, "  " + paint(clipped(message or mark + summary, room),
                                            "1;33" if message else "1;32"), rule,
                         "  " + paint(clipped(hint, room), "36")])
            draw(rows[-height:], None, before)
            before = rows
            while not select.select([fd], [], [], .15)[0] and size == shutil.get_terminal_size():
                pass
            if size != shutil.get_terminal_size():
                continue
            event = read_event(fd)
            message = ""
            mouse = re.fullmatch(rb"\033\[<(\d+);(\d+);(\d+)([Mm])", event)
            if mouse:
                button, _, y = map(int, mouse.groups()[:3])
                if mouse[4] == b"m":
                    continue
                if button == 0 and start < y <= start + page:
                    index = first + y - start - 1
                    event = b" " if multiple else b"\r"
                elif button == 0 and y >= height - 2:
                    event = b"\r"
                elif button in (64, 65):
                    event = b"k" if button == 64 else b"j"
                else:
                    continue
            if event in (b"\033", b"q"):
                raise Back
            if event in (b"\r", b"\n") or (not multiple and event == b" "):
                if not multiple:
                    return keys[index]
                if 2 <= len(selected) <= 6:
                    return ["ollama" if k == "local2" else k for k in selected]
                message = "Choose at most six agents" if len(selected) > 6 else "Select an author and at least one reviewer"
            elif multiple and event in (b"\x08", b"\x7f"):
                selected.clear()
            elif multiple and event in (b" ", b"a", b"A"):
                key = keys[index]
                if key in selected:
                    selected.remove(key)
                    if key == "ollama" and "local2" in selected and event == b" ":
                        selected[selected.index("local2")] = "ollama"
                elif event == b" ":
                    selected.append(key)
                if event != b" ":
                    selected.insert(0, key)
            else:
                index = move(event, index, len(keys), page)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
        print(f"\033[?1006l\033[?1000l\033[?25h\033[{shutil.get_terminal_size().lines};1H\033[2K", end="", flush=True)
