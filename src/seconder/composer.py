# SPDX-License-Identifier: MIT
"""A scrollable transcript and an input area pinned to the last terminal rows."""
from dataclasses import dataclass, field
import os
import re
import select
import shutil
import sys
import termios
import tty

from . import clipboard, panel
from .screen import ask, cell_index, cell_width, clean, one, paint, rich, selection, truecolor, wrap


@dataclass
class Draft:
    value: str = ""
    pos: int = 0
    images: list = field(default_factory=list)
    include: bool = True
    offset: int = 0
    notice: str = ""

    def insert(self, value):
        if len(self.value) + len(value) > 48000:
            self.notice = "Text too long. Shorten the draft."
            return
        self.value = self.value[:self.pos] + value + self.value[self.pos:]
        self.pos += len(value)

    def edit(self, event):
        if event == b"\x16":
            try:
                if len(self.images) >= 4:
                    raise panel.Halt("Four images attached")
                data = clipboard.image()
                if data in self.images:
                    raise panel.Halt("Already attached")
                self.images.append(data)
                self.notice = f"Attached {len(data):,} bytes"
            except (panel.Halt, OSError) as exc:
                self.notice = one(exc)
        elif event == b"\x12" and self.images:
            self.images.pop()
        elif event == b"\x15":
            self.value, self.pos = "", 0
        elif event in (b"\x08", b"\x7f") and self.pos:
            self.pos -= 1
            self.value = self.value[:self.pos] + self.value[self.pos+1:]
        elif event == b"\033[3~":
            self.value = self.value[:self.pos] + self.value[self.pos+1:]
        elif event in (b"\x01", b"\033[H", b"\033OH"):
            self.pos = 0
        elif event in (b"\x05", b"\033[F", b"\033OF"):
            self.pos = len(self.value)
        elif event in (b"\033[D", b"\033OD"):
            self.pos = max(0, self.pos - 1)
        elif event in (b"\033[C", b"\033OC"):
            self.pos = min(len(self.value), self.pos + 1)
        elif event in (b"\x0a", b"\033[13;2u"):
            self.insert("\n")
        elif event.startswith(b"\033[200~"):
            pasted = event[6:-6].decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n")
            self.insert(clean(pasted).expandtabs(4))
        elif event[0] >= 32 and event != b"\x7f":
            self.insert(clean(event.decode("utf-8", "replace")))


def read_event(fd):
    data = os.read(fd, 1)
    if not data or data == b"\x04":
        raise EOFError
    if data == b"\033":
        while len(data) < 40 and select.select([fd], [], [], .06)[0]:
            part = os.read(fd, 1)
            if not part:
                raise EOFError
            data += part
            if len(data) >= 3 and (part.isalpha() or part == b"~"):
                break
        if data == b"\033[200~":
            buf = bytearray(data)
            while not buf.endswith(b"\033[201~"):
                if not select.select([fd], [], [], 3)[0]:
                    raise panel.Halt("Incomplete paste")
                part = os.read(fd, 1)
                if not part or len(buf) >= 48012:
                    raise panel.Halt("Incomplete paste or text too long")
                buf.extend(part)
            return bytes(buf)
    elif data[0] >= 192:
        length = 2 if data[0] < 224 else 3 if data[0] < 240 else 4
        while len(data) < length and select.select([fd], [], [], .1)[0]:
            part = os.read(fd, length - len(data))
            if not part:
                break
            data += part
    return data


def clipped(line, size):
    return line[:cell_index(line, max(0, size))]


def input_rows(draft, size, count):
    lines = [""]
    cells = 0
    row = col = 0
    for index, char in enumerate(draft.value):
        w = cell_width(char)
        if char != "\n" and cells + w > size:
            lines.append("")
            cells = 0
        if index == draft.pos:
            row, col = len(lines) - 1, cells
        if char == "\n":
            lines.append("")
            cells = 0
        else:
            lines[-1] += char
            cells += w
    if draft.pos == len(draft.value):
        row, col = len(lines) - 1, cells
    first = max(0, row - count + 1)
    return lines[first:first + count], row - first, col


def styled(line):
    if line.startswith("seconder  /  "):
        return paint("seconder", "1;36") + paint(line[8:], "1")
    if line.startswith("Providers    ›"):
        return paint("Providers", "1;36") + paint(line[9:], "2")
    if line.startswith(("❯ ", "✓ ")) or (line.startswith("● ") and line.endswith("Review")):
        return paint(line, "1;32")
    if line.startswith(("◆ ", "▸ ", "● ")):
        return paint(line, "1;36")
    if line.startswith(("REVISE", "UNSURE", "Stopped", "WARNING", "LIMIT", "Sign in only")):
        return paint(line, "1;33")
    if line.startswith(("AGREE", "Agreed")):
        return paint(line, "32")
    if line.startswith(("Tokens ", "Check ", "Included ", "Image ")):
        return paint(line, "2")
    return line


def layout(lines, draft, columns, height, status, footer, mark=None):
    columns, height = max(1, columns), max(1, height)
    area = max(1, columns - 4)
    entry, row, col = input_rows(draft, area, max(1, min(6, height // 3)))
    page = max(0, height - len(entry) - 4)
    draft.offset = max(0, min(draft.offset, max(0, len(lines) - page)))
    first = max(0, len(lines) - page - draft.offset)
    rows = []
    for i in range(first, min(first + page, len(lines))):
        line = lines[i]
        if mark and mark[0][0] <= i <= mark[1][0]:
            (a, x), (b, y) = mark
            left, right = x if i == a else 0, y + 1 if i == b else len(line)
            content = line[:left] + paint(line[left:right], "7") + line[right:]
        else:
            content = styled(line)
        rows.append("  " + content)
    rows.extend([""] * (page - len(rows)))
    info = draft.notice or status
    if draft.images:
        info = f"{len(draft.images)} image(s)  ·  " + info
    if draft.offset:
        info = f"↑ {draft.offset} lines above latest   " + info
    rule = paint("─" * columns, "rule")
    info = clipped(one(info), columns - 2)
    right = "Ctrl+O  Transcript"
    gap = columns - 2 - sum(map(cell_width, info)) - len(right)
    if gap > 3 and info.startswith("✻"):
        info += " " * gap + right
    color = "1;33" if info.startswith(("LIMIT", "WARNING")) else "1;36" if draft.notice else "2"
    rows.extend([" " + paint(info, color), rule])
    rows.extend((paint("❯ ", "1;32") if i == 0 else "  ") + line for i, line in enumerate(entry))
    label, _, hint = footer.partition("   ")
    label = clipped("  ▸▸ " + label, columns - 1)
    hint = clipped("   " + hint, columns - 1 - sum(map(cell_width, label)))
    rows.extend([rule, paint(label, "1;36") + paint(hint, "2")])
    cursor = (max(1, height - 1 - len(entry) + row), min(columns, col + 3))
    return rows[-height:], cursor, first, page


def draw(rows, cursor, previous):
    changes = ["\033[?25l"]
    base = "\033[0;48;2;25;22;34;38;2;243;239;251m" if truecolor() and "NO_COLOR" not in os.environ else ""
    if not previous:
        changes.append("\033[2J")
    for i, line in enumerate(rows):
        if i >= len(previous) or line != previous[i]:
            if base:
                line = line.replace("\033[0m", base)
            changes.append(f"\033[{i+1};1H" + base + "\033[2K" + line + "\033[0m")
    if cursor:
        changes.append(f"\033[{cursor[0]};{cursor[1]}H\033[?25h")
    sys.stdout.write("".join(changes))
    sys.stdout.flush()


def compose(body, draft, status, footer, *, chat=False, actions=False, images=True):
    """Return an action without sending anything or discarding the draft."""
    if not rich() or not sys.stdin.isatty():
        print(clean(body), one(status), sep="\n")
        value = ask("Choice" if actions else "❯")
        if actions:
            return value.lower()
        draft.value = value
        return "submit"
    fd = sys.stdin.fileno()
    previous = termios.tcgetattr(fd)
    before, size, anchor, mark = [], None, None, None
    menu = actions
    try:
        tty.setcbreak(fd, termios.TCSANOW)
        attrs = termios.tcgetattr(fd)
        attrs[0] &= ~termios.ICRNL
        termios.tcsetattr(fd, termios.TCSANOW, attrs)
        print("\033[?2004h\033[?1002h\033[?1006h", end="")
        while True:
            current = shutil.get_terminal_size()
            if size != current:
                size = current
                lines, soft = wrap(clean(body).rstrip(), max(1, size.columns - 3))
                before, anchor, mark = [], None, None
            hint = footer(draft) if callable(footer) else footer
            if menu and not actions:
                hint = "Actions   F Type  S Sign in  D Diff  U Usage  E Rename  B Sessions  Q Quit"
            info = status(draft) if callable(status) else status
            rows, cursor, first, page = layout(lines, draft, *size, info, hint, mark)
            draw(rows, cursor, before)
            before = rows
            while not select.select([fd], [], [], .15)[0] and size == shutil.get_terminal_size():
                pass
            if size != shutil.get_terminal_size():
                continue
            event = read_event(fd)
            draft.notice = ""
            mouse = re.fullmatch(rb"\033\[<(\d+);(\d+);(\d+)([Mm])", event)
            if mouse:
                button, x, y = map(int, mouse.groups()[:3])
                if button in (64, 65):
                    draft.offset += 3 if button == 64 else -3
                elif button in (0, 32) and 1 <= y <= page and first + y <= len(lines):
                    i = first + y - 1
                    end = (i, cell_index(lines[i], max(0, x - 3)))
                    if button == 0 and mouse[4] == b"M":
                        anchor = end
                    elif anchor:
                        mark = sorted((anchor, end))
                        if mouse[4] == b"m":
                            chosen = selection(lines, *mark, soft)
                            if chosen and anchor != end:
                                try:
                                    draft.notice = clipboard.copy(chosen)
                                except panel.Halt as exc:
                                    draft.notice = one(exc)
                            anchor = mark = None
                else:
                    anchor = mark = None
                continue
            if event in (b"\033[5~", b"\033[6~"):
                draft.offset += max(1, page - 1) * (1 if event == b"\033[5~" else -1)
            elif chat and event == b"\x0f":
                return "t"
            elif event == b"\033":
                if actions or not chat:
                    return "back"
                menu = not menu
            elif menu:
                if not actions and event.lower() in (b"f", b"\r", b"\n"):
                    menu = False
                elif len(event) == 1 and event.lower() in b"bqtduecrs":
                    return event.decode().lower()
            elif event == b"\r":
                return "submit"
            elif chat and event == b"\033[Z":
                draft.include = not draft.include
            elif event == b"\x16" and not images:
                draft.notice = "Use your terminal's paste shortcut for text"
            else:
                draft.edit(event)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, previous)
        sys.stdout.write(f"\033[?1006l\033[?1002l\033[?2004l\033[?25h\033[{shutil.get_terminal_size().lines};1H\033[2K")
        sys.stdout.flush()
