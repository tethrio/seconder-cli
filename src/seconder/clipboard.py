# SPDX-License-Identifier: MIT
"""Desktop clipboard access only on explicit paste or text selection."""
import os
import resource
import shutil
import struct
import subprocess
import tempfile
import zlib

from . import panel

LIMIT = 5 * 1024 * 1024


def backend(write):
    if os.environ.get("WAYLAND_DISPLAY"):
        program = shutil.which("wl-copy" if write else "wl-paste")
        if program:
            return [program, "--type"] if write else [program, "--no-newline", "--type"]
    if os.environ.get("DISPLAY") and shutil.which("xclip"):
        return [shutil.which("xclip"), "-selection", "clipboard", "-in" if write else "-out", "-target"]
    raise panel.Halt("Clipboard unavailable. Install wl-clipboard or xclip on the desktop.")


def copy(value):
    cmd = backend(True)
    target = "UTF8_STRING" if "-target" in cmd else "text/plain;charset=utf-8"
    try:
        subprocess.run([*cmd, target], input=value.encode(), timeout=4, check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        raise panel.Halt("Copy failed. Check clipboard access.") from exc
    return f"{len(value)} characters copied to clipboard"


def limit_output():
    resource.setrlimit(resource.RLIMIT_FSIZE, (LIMIT + 1, LIMIT + 1))


def image():
    cmd = backend(False)
    for mime in ("image/png", "image/jpeg"):
        with tempfile.TemporaryFile() as f:
            try:
                result = subprocess.run([*cmd, mime], timeout=5, stdout=f, stderr=subprocess.DEVNULL,
                                        stdin=subprocess.DEVNULL, preexec_fn=limit_output)
            except (OSError, subprocess.SubprocessError) as exc:
                raise panel.Halt("Clipboard access failed") from exc
            if f.tell() > LIMIT:
                raise panel.Halt("Choose an image no larger than 5 MiB")
            if result.returncode:
                continue
            f.seek(0)
            data = f.read(LIMIT + 1)
            filename(data)
            return data
    raise panel.Halt("No PNG or JPEG image on the clipboard")


def filename(data):
    if not data or len(data) > LIMIT:
        raise panel.Halt("Choose an image no larger than 5 MiB")
    if (data.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR") and len(data) >= 57
            and data.endswith(b"IEND\xaeB\x60\x82")
            and zlib.crc32(data[12:29]) == struct.unpack(">I", data[29:33])[0]):
        ext = ".png"
    elif data.startswith(b"\xff\xd8\xff") and data.endswith(b"\xff\xd9"):
        ext = ".jpg"
    else:
        raise panel.Halt("Expected PNG or JPEG image data")
    return panel.digest(data) + ext
