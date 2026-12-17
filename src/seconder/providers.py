# SPDX-License-Identifier: MIT
"""Small, bounded requests through the user's own provider clients."""
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import runner
from .panel import Halt, load, packed, schema

NATIVE = ("codex", "claude")
STATUS = {"codex": ["login", "status"], "claude": ["auth", "status", "--json"]}
LOGIN = {"codex": ["login"], "claude": ["auth", "login"]}


def environment():
    allowed = ("PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TERM",
               "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "DISPLAY", "WAYLAND_DISPLAY",
               "XAUTHORITY", "XDG_CONFIG_HOME", "CODEX_HOME", "CLAUDE_CONFIG_DIR")
    env = {k: os.environ[k] for k in allowed if k in os.environ}
    env["PATH"] = os.pathsep.join(p for p in os.get_exec_path() if os.path.isabs(p))
    return env


def program(name):
    if name not in NATIVE:
        raise Halt("Unsupported provider")
    path = shutil.which(name, path=environment()["PATH"])
    if not path:
        raise Halt(f"Install the official {name} CLI first")
    return path


def login(name):
    exe = program(name)
    with tempfile.TemporaryDirectory(prefix="seconder-login-") as tmp:
        return subprocess.call([exe, *LOGIN[name]], cwd=tmp, env=environment())


def measured(raw, fields):
    if not isinstance(raw, dict):
        return None
    counters = {label: raw[key] for label, key in fields.items()
                if type(raw.get(key)) is int and raw[key] >= 0}
    if not all(k in counters for k in ("input", "output")):
        return None
    return counters


def codex_reply(lines):
    terminal = message = None
    for line in lines:
        event = load(line)
        if not isinstance(event, dict) or terminal is not None:
            raise Halt("Invalid Codex event order")
        kind = event.get("type")
        if kind == "turn.completed":
            terminal = event
        elif kind in ("item.started", "item.completed", "item.updated"):
            item = event.get("item")
            if not isinstance(item, dict) or item.get("type") not in ("reasoning", "agent_message"):
                raise Halt("Unexpected Codex action")
            if kind == "item.completed" and item["type"] == "agent_message":
                if message is not None:
                    raise Halt("More than one Codex answer")
                message = item.get("text")
        elif kind not in ("thread.started", "turn.started"):
            raise Halt("Codex returned an error or unknown event")
    if not terminal or not message:
        raise Halt("Incomplete Codex answer")
    usage = measured(terminal.get("usage"), {"input": "input_tokens", "output": "output_tokens",
                                            "cached_input": "cached_input_tokens",
                                            "reasoning": "reasoning_output_tokens"})
    return message, usage


def claude_reply(lines):
    item = load(b"\n".join(lines))
    if (not isinstance(item, dict) or item.get("type") != "result" or
            item.get("subtype") != "success" or item.get("is_error") is not False or
            item.get("num_turns", 1) != 1 or item.get("permission_denials")):
        raise Halt("Claude returned an incomplete answer or more than one turn")
    usage = measured(item.get("usage"), {"input": "input_tokens", "output": "output_tokens",
                                         "cache_read": "cache_read_input_tokens",
                                         "cache_write": "cache_creation_input_tokens"})
    return item.get("result"), usage


def local_models(data):
    tags = {}
    if not isinstance(data, dict) or not isinstance(data.get("models"), list):
        raise Halt("Invalid Ollama model list")
    for entry in data["models"]:
        if not isinstance(entry, dict):
            continue
        name, meta, ident = entry.get("name"), entry.get("details"), entry.get("digest")
        if (not isinstance(name, str) or "cloud" in name.lower() or entry.get("remote_host")
                or entry.get("remote_model") or not isinstance(meta, dict)
                or meta.get("format") != "gguf" or not isinstance(ident, str)
                or len(ident) != 64 or any(x not in "abcdef0123456789" for x in ident)):
            continue
        tags[name] = ident
    return tags


class Clients:
    def __init__(self, timeout, cancelled):
        self.end = time.monotonic() + timeout
        self.cancelled = cancelled
        self.pins = {}
        self.paths = {}

    def remaining(self):
        if self.cancelled:
            raise Halt("Interrupted")
        left = self.end - time.monotonic()
        if left <= 0:
            raise Halt("Time limit reached")
        return left

    def invoke(self, name, cmd, prompt=b"", *, quick=False, spec=None):
        with tempfile.TemporaryDirectory(prefix="seconder-") as d:
            if spec is not None:
                path = Path(d) / "schema.json"
                path.write_text(packed(spec))
                cmd = [*cmd, "--output-schema", str(path), "-"]
            left = self.remaining()
            caps = runner.Limits(min(15, left) if quick else left, 1048576, 2097152, 32768)
            env = environment() if name in NATIVE else {"PATH": "/usr/bin:/bin"}
            result = runner.run(cmd, prompt, env, d, caps, self.cancelled)
            self.remaining()
        if result.reason != runner.EXIT or result.exit_status:
            if result.reason == runner.EXIT and name in NATIVE:
                message = (b" ".join(result.lines) + result.stderr).lower()
                if any(s in message for s in (b"weekly limit", b"usage limit", b"rate limit",
                                              b"rate_limit", b"usage_limit")):
                    raise Halt(f"{name} reached a usage limit. Check the provider for the reset time.")
            reason = result.reason if result.reason != runner.EXIT else f"exit {result.exit_status}"
            raise Halt(f"{name} failed ({reason}). Check the official client and plan limits.")
        return result

    def check_login(self, name):
        path = program(name)
        result = self.invoke(name, [path, *STATUS[name]], quick=True)
        if name == "codex":
            ok = b"logged in using chatgpt" in (b" ".join(result.lines) + result.stderr).lower()
        else:
            info = load(b"\n".join(result.lines))
            ok = (isinstance(info, dict) and info.get("loggedIn") is True and
                  info.get("authMethod") == "claude.ai" and not info.get("apiKeySource"))
        if not ok:
            raise Halt(f"Expected a plan login. Check 'seconder login {name}'.")
        self.paths[name] = path

    def ollama(self, body=None):
        client = Path(__file__).with_name("local_http.py")
        reply = self.invoke("ollama", [sys.executable, "-I", "-S", str(client)],
                            packed(body).encode() if body else b"", quick=not body)
        return load(b"\n".join(reply.lines))

    def prepare(self, names):
        for agent in names:
            kind, _, model = agent.partition(":")
            if kind in NATIVE and kind not in self.paths:
                self.check_login(kind)
            if kind == "ollama":
                ident = local_models(self.ollama()).get(model)
                if not ident or ident in self.pins.values():
                    raise Halt("Choose distinct installed Ollama models with exact tags")
                self.pins[model] = ident

    def local(self, model, prompt, first):
        def check():
            if local_models(self.ollama()).get(model) != self.pins[model]:
                raise Halt("Ollama model changed")
        check()
        spec = schema(first)
        for key, field in spec["properties"].items():
            if key != "verdict":
                field["description"] = "Use one short sentence. No formatting."
        data = self.ollama({"model": model, "stream": False, "keep_alive": 0, "think": False,
                            "format": spec,
                            "messages": [{"role": "system", "content": "One short sentence per field. "
                                          "Use fewer than 240 characters per field. No formatting."},
                                         {"role": "user", "content": prompt.decode()}],
                            "options": {"temperature": 0, "num_predict": 1024, "num_ctx": 8192}})
        check()
        msg = data.get("message") if isinstance(data, dict) else None
        if (not isinstance(msg, dict) or msg.get("role") != "assistant" or msg.get("tool_calls")
                or data.get("done") is not True or data.get("done_reason") != "stop"
                or data.get("model") != model or data.get("error")):
            raise Halt("Incomplete Ollama reply")
        return msg.get("content"), measured(data, {"input": "prompt_eval_count", "output": "eval_count"})

    def send(self, agent, prompt, first):
        kind, _, model = agent.partition(":")
        if (kind == "ollama" and model not in self.pins) or (kind in NATIVE and kind not in self.paths):
            self.prepare([agent])
        if kind == "ollama":
            if len(prompt) > 6000:
                raise Halt("Reduce the Ollama input to 6000 bytes including instructions")
            return self.local(model, prompt, first)
        options = ["--model", model] if model else []
        if kind == "codex":
            cmd = [self.paths[kind], "exec", "--json", "--ephemeral", "--skip-git-repo-check",
                   "--ignore-user-config", "--sandbox", "read-only", "--disable", "shell_tool",
                   "-c", 'web_search="disabled"', "-c", 'model_reasoning_effort="low"', *options]
            result = self.invoke(kind, cmd, prompt, spec=schema(first))
            return codex_reply(result.lines)
        cmd = [self.paths[kind], "-p", "--output-format", "json", "--no-session-persistence",
               "--tools", "", "--safe-mode", "--disable-slash-commands", "--strict-mcp-config",
               "--mcp-config", '{"mcpServers":{}}', "--permission-mode", "dontAsk",
               "--system-prompt", "Return only the requested JSON. Do not use tools.",
               "--effort", "low", *options]
        return claude_reply(self.invoke(kind, cmd, prompt).lines)
