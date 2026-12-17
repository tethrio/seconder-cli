# SPDX-License-Identifier: MIT
"""Read only quota windows. No account identifiers or balances are retained."""
from datetime import datetime
import os
import select
import signal
import subprocess
import tempfile
import time

from . import __version__, panel, providers


def snapshot(result):
    bucket = result.get("rateLimits") or {}
    windows = []
    for key in ("primary", "secondary"):
        window = bucket.get(key) or {}
        percent = window.get("usedPercent")
        if type(percent) not in (int, float) or not 0 <= percent <= 100:
            continue
        deadline, minutes = window.get("resetsAt"), window.get("windowDurationMins")
        windows.append({"used": percent,
                        "reset": deadline if type(deadline) is int and 0 < deadline < 32503680000 else None,
                        "minutes": minutes if type(minutes) is int and minutes > 0 else None})
    return {"source": "Codex", "checked": int(time.time()), "windows": windows,
            "blocked": result.get("ordinaryUsageAllowed") is False or bucket.get("spendControlReached") is True}


def codex():
    client = providers.Clients(15, [])
    client.check_login("codex")
    with tempfile.TemporaryDirectory() as folder, subprocess.Popen(
            [client.paths["codex"], "app-server", "--stdio"], cwd=folder,
            env=providers.environment(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, start_new_session=True, bufsize=0) as proc:
        buf = bytearray()

        def send(message):
            proc.stdin.write((panel.packed(message) + "\n").encode())

        def receive(number):
            while True:
                if b"\n" not in buf:
                    if not select.select([proc.stdout], [], [], client.remaining())[0]:
                        raise panel.Halt("Codex usage timed out")
                    chunk = os.read(proc.stdout.fileno(), 65536)
                    if not chunk or len(buf) + len(chunk) > 1048576:
                        raise panel.Halt("No Codex usage data")
                    buf.extend(chunk)
                    continue
                line, _, rest = buf.partition(b"\n")
                buf[:] = rest
                data = panel.load(line.decode())
                if data.get("id") == number:
                    if "result" not in data:
                        raise panel.Halt("Codex usage unavailable")
                    return data["result"]

        try:
            info = {"name": "seconder", "title": "Seconder", "version": __version__}
            send({"method": "initialize", "id": 1, "params": {"clientInfo": info}})
            receive(1)
            send({"method": "initialized", "params": {}})
            send({"method": "account/rateLimits/read", "id": 2})
            return snapshot(receive(2))
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def refresh(records):
    try:
        records["codex"] = codex()
        return True
    except (panel.Halt, AttributeError, OSError, TypeError, ValueError, subprocess.SubprocessError):
        return False


def manual(percent, reset=None):
    if not 0 <= percent <= 100 or (reset and reset <= time.time()):
        raise panel.Halt("Choose 0 to 100 and a future reset time")
    return {"source": "manual", "checked": int(time.time()), "blocked": False,
            "windows": [{"used": percent, "reset": reset, "minutes": None}]}


def active(record):
    return [w for w in record.get("windows", []) if not w["reset"] or w["reset"] > time.time()]


def level(record):
    if record.get("blocked"):
        return 100
    return max((w["used"] for w in active(record)), default=-1)


def status(name, record):
    if name == "ollama":
        return "Local  ·  no plan quota"
    windows = active(record)
    if not windows and not record.get("blocked"):
        return "Unknown  ·  check the provider"
    parts = []
    for window in windows:
        mins = window["minutes"]
        label = {10080: "week", 300: "5h", 1440: "day"}.get(mins, f"{mins}m" if mins else "plan")
        line = f"{label} {window['used']:g}% used"
        if window["reset"]:
            line += datetime.fromtimestamp(window["reset"]).strftime(" · resets %d %b %H:%M")
        parts.append(line)
    prefix = "LIMIT   " if level(record) >= 100 else "WARNING   " if level(record) >= 80 else ""
    stamp = datetime.fromtimestamp(record["checked"]).strftime("%d %b %H:%M")
    return prefix + " / ".join(parts) + f"  ({record['source']} · {stamp})"
