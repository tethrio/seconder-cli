# SPDX-License-Identifier: MIT
"""A single manual step. No provider program or credentials are used for that step."""
import os
import secrets
from pathlib import Path

from .panel import Halt, digest, load, packed, read_file


class Pending(Exception):
    """The operator now owns the next step."""


def write_private(path, data):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)


def instructions(raw, key):
    return (f'Include the extra JSON field "request_id":"{key}" in the reply.\n'.encode() + raw + b"\n")


class Exchange:
    def __init__(self, report, folder, reply, draft):
        self.index = next(i for i, n in enumerate(report["agents"]) if n.startswith("manual:"))
        self.folder = Path(folder)
        self.resume = reply is not None
        self.binding = digest(packed([report["task_sha256"], report["agents"],
                                      report["conditional"], report["required"], draft]).encode())
        if not self.resume:
            if self.folder.exists() or self.folder.is_symlink():
                raise Halt("Choose a new handoff directory or supply --reply to continue")
            if not self.folder.parent.is_dir():
                raise Halt("The parent of the handoff directory must exist")
            return
        if self.folder.is_symlink() or not self.folder.is_dir() or self.folder.stat().st_mode & 0o077:
            raise Halt("Use your original private handoff directory")
        self.saved = load(read_file(self.folder / "state.json", 1000000))
        if (not isinstance(self.saved, dict) or self.saved.get("binding") != self.binding or
                not isinstance(self.saved.get("calls"), list) or len(self.saved["calls"]) != self.index):
            raise Halt("Task, agents or inputs changed since the handoff")
        self.reply = load(read_file(reply, 32768))
        if not isinstance(self.reply, dict) or "request_id" not in self.reply:
            raise Halt("Include the request_id from request.txt")

    def restore(self, index, call):
        old = self.saved["calls"][index]
        if (not isinstance(old, dict) or old.get("prompt_sha256") != call["prompt_sha256"]
                or old.get("agent") != call["agent"] or not isinstance(old.get("reply"), dict)):
            raise Halt("Previous answer does not match this request")
        call["restored"] = True
        return packed(old["reply"]), old.get("usage") if valid_usage(old.get("usage")) else None

    def manual(self, report, raw):
        nonce = self.saved.get("nonce") if self.resume else secrets.token_hex(16)
        if not isinstance(nonce, str) or len(nonce) != 32:
            raise Halt("Invalid handoff state")
        key = digest((nonce + self.binding).encode() + raw)
        content = instructions(raw, key)
        current = report["calls"][-1]
        current["manual"] = True
        if self.resume:
            request = read_file(self.folder / "request.txt", 1010000).encode()
            if (request != content or self.saved.get("request_id") != key or
                    self.reply.pop("request_id") != key):
                raise Halt("Reply or request does not match the original handoff")
            return packed(self.reply), None
        self.folder.mkdir(mode=0o700)
        write_private(self.folder / "request.txt", content)
        state = {"binding": self.binding, "nonce": nonce, "request_id": key,
                 "calls": report["calls"][:-1]}
        write_private(self.folder / "state.json", packed(state).encode())
        report["state"] = "waiting_for_reply"
        raise Pending()


def valid_usage(value):
    return (isinstance(value, dict) and set(value) <= {"input", "output", "cached_input", "reasoning"}
            and {"input", "output"} <= set(value) and all(type(n) is int and n >= 0 for n in value.values()))
