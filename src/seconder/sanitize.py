# SPDX-License-Identifier: MIT
"""Strips terminal control sequences from model output before it is displayed."""

import re

# CSI and OSC sequences, then any remaining C0/C1 control characters except tab and newline.
_ESCAPES = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x9b[0-?]*[ -/]*[@-~]"
                      r"|(?:\x1b\]|\x9d)[^\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c)?|\x1b[@-_]")
_CONTROLS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def for_terminal(text):
    return _CONTROLS.sub("", _ESCAPES.sub("", text))


def redact(text, secrets):
    """Replaces each secret value with [redacted]."""
    for s in secrets:
        text = text.replace(s, "[redacted]")
    return text
