# SPDX-License-Identifier: MIT
"""Private interactive sessions. Only an explicit turn can contact a provider."""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import re
import secrets
import time

from . import clipboard, exchange, limits, panel, providers

WEB = {
    "claude": ("Claude", "https://claude.ai/"),
    "gemini": ("Gemini", "https://gemini.google.com/"),
    "grok": ("Grok", "https://grok.com/"),
    "chatgpt": ("ChatGPT", "https://chatgpt.com/"),
    "copilot": ("Microsoft Copilot", "https://copilot.microsoft.com/"),
    "github": ("GitHub Copilot", "https://github.com/copilot"),
    "perplexity": ("Perplexity", "https://www.perplexity.ai/"),
    "deepseek": ("DeepSeek", "https://chat.deepseek.com/"),
    "mistral": ("Mistral Vibe", "https://chat.mistral.ai/"),
    "qwen": ("Qwen", "https://chat.qwen.ai/"),
    "kimi": ("Kimi", "https://www.kimi.com/"),
    "meta": ("Meta AI", "https://www.meta.ai/"),
    "zai": ("Z.ai", "https://chat.z.ai/"),
    "poe": ("Poe", "https://poe.com/"),
    "openrouter": ("OpenRouter", "https://openrouter.ai/chat"),
    "huggingchat": ("HuggingChat", "https://huggingface.co/chat/"),
    "you": ("You.com", "https://you.com/"),
}
SITES = {key: url for key, (_, url) in WEB.items()}
MANUAL = (*SITES, "other")
EFFORTS = ("low", "medium", "high", "xhigh")
ID = re.compile(r"[a-f0-9]{10}")
DONE = {"agreement", "needs_review"}
MAX_BYTES = 16_000_000


def home():
    root = Path(os.environ.get("XDG_STATE_HOME", ""))
    if not root.is_absolute():
        root = Path.home() / ".local" / "state"
    return root / "seconder" / "sessions"


def private(path, folder=True):
    st = path.lstat()
    if (path.is_symlink() or st.st_uid != os.getuid() or st.st_mode & 0o077
            or not (path.is_dir() if folder else path.is_file())):
        raise panel.Halt("Use a private session directory and files owned by your account")
    return path


def directory(key, create=False):
    if not isinstance(key, str) or not ID.fullmatch(key):
        raise panel.Halt("Invalid session ID")
    root = home()
    for path in (root.parent, root):
        if create:
            path.mkdir(parents=True, mode=0o700, exist_ok=True)
        private(path)
    folder = root / key
    if create:
        folder.mkdir(mode=0o700)
    return private(folder)


def names(people):
    result = []
    for item in people:
        who = item["provider"]
        model, effort = item["model"], item["effort"]
        if (who not in (*MANUAL, "codex", "ollama") or not isinstance(model, str)
                or len(model) > 120 or not model.isprintable()
                or effort not in (*EFFORTS, "default")):
            raise panel.Halt("Check the selected providers, models and effort")
        if who == "codex" and effort not in EFFORTS:
            raise panel.Halt("Choose a Codex effort level")
        result.append("manual:" + who if who in MANUAL else who + (":" + model if model else ""))
    panel.agents(result, None, interactive=True)
    online = [person["provider"] for person in people if person["provider"] != "ollama"]
    if len(set(online)) != len(online):
        raise panel.Halt("Choose each online provider once")
    return result


def read(key):
    path = private(directory(key) / "session.json", False)
    obj = panel.load(panel.read_file(path, MAX_BYTES))
    try:
        if (not isinstance(obj, dict) or obj.pop("checksum", "") != panel.fingerprint(obj)
                or obj["id"] != key or obj["format"] != 1 or not isinstance(obj["title"], str)
                or type(obj["updated"]) is not int or not isinstance(obj["turns"], list)
                or not obj["turns"] or not isinstance(obj["people"], list)):
            raise ValueError
        agents = names(obj["people"])
        if not isinstance(obj["usage"], dict):
            raise ValueError
        for who, data in obj["usage"].items():
            if who not in (*MANUAL, "codex"):
                raise ValueError
            limits.status(who, data)
        for turn in obj["turns"]:
            if not isinstance(turn["question"], str) or type(turn["context"]) is not bool:
                raise ValueError
            report = turn["report"]
            if report:
                if (report["agents"] != agents or report["state"] not in DONE | {"waiting_for_reply", "incomplete"}
                        or not isinstance(report["calls"], list) or len(report["calls"]) > len(agents)):
                    raise ValueError
                for i, call in enumerate(report["calls"]):
                    if call["agent"] != agents[i]:
                        raise ValueError
                    if "reply" in call:
                        panel.parse_reply(panel.packed(call["reply"]), i == 0)
            if turn.get("pending") and not re.fullmatch("[0-9a-f]{64}", turn["pending"]):
                raise ValueError
        return obj
    except (AttributeError, KeyError, TypeError, IndexError, ValueError, OverflowError, RecursionError) as exc:
        raise panel.Halt("Cannot read this session. Check its format and checksum.") from exc


def save(obj):
    folder = directory(obj["id"])
    obj["updated"] = time.time_ns()
    raw = panel.packed({**obj, "checksum": panel.fingerprint(obj)}).encode()
    if len(raw) > MAX_BYTES:
        raise panel.Halt("Session is full. Start another session.")
    tmp = folder / (".writing-" + secrets.token_hex(8))
    exchange.write_private(tmp, raw)
    os.replace(tmp, folder / "session.json")


@contextmanager
def locked(obj):
    fd = os.open(directory(obj["id"]), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise panel.Halt("Session busy in another terminal") from exc
        if read(obj["id"])["updated"] != obj["updated"]:
            raise panel.Halt("Session changed elsewhere. Open it again.")
        yield
    finally:
        os.close(fd)


def new(people, question, images=(), usage=None):
    names(people)
    question = question.strip()
    panel.task_input(question, [], 48000)
    obj = {"id": secrets.token_hex(5), "format": 1, "title": " ".join(question.split())[:80],
           "people": people, "usage": usage or {},
           "turns": [{"question": question, "context": False, "report": None}]}
    directory(obj["id"], create=True)
    attach(obj, obj["turns"][-1], images)
    save(obj)
    return obj


def state(obj):
    return (obj["turns"][-1]["report"] or {}).get("state", "draft")


def catalog(query=""):
    root = home()
    if not root.exists():
        return [], 0
    private(root.parent)
    private(root)
    rows, skipped = [], 0
    for path in root.iterdir():
        if not ID.fullmatch(path.name):
            continue
        try:
            obj = read(path.name)
            if query.casefold() in (obj["title"] + " " + obj["id"]).casefold():
                rows.append({"id": obj["id"], "title": obj["title"], "updated": obj["updated"],
                             "turns": len(obj["turns"]), "state": state(obj), "agents": names(obj["people"])})
        except (panel.Halt, OSError, UnicodeError):
            skipped += 1
    return sorted(rows, key=lambda r: r["updated"], reverse=True), skipped


def find(prefix=None):
    rows, _ = catalog()
    matches = [r["id"] for r in rows if not prefix or r["id"].startswith(prefix)]
    if not matches or (prefix and len(matches) != 1):
        raise panel.Halt("No unique match. Check 'seconder sessions'.")
    return read(matches[0])


def follow(obj, question, include):
    if state(obj) not in DONE:
        raise panel.Halt("Finish the current turn first")
    panel.task_input(question, [], 48000)
    return {"question": question.strip(), "context": include, "report": None}


def attach(obj, turn, images):
    if len(images) > 4:
        raise panel.Halt("Choose up to four images")
    turn["images"] = []
    for data in images:
        name = clipboard.filename(data)
        path = directory(obj["id"]) / name
        if not path.exists():
            exchange.write_private(path, data)
        if name not in turn["images"]:
            turn["images"].append(name)


def attachments(obj):
    images = []
    names = obj["turns"][-1].get("images", [])
    if not isinstance(names, list) or len(names) > 4:
        raise panel.Halt("Invalid attachments")
    for name in names:
        if not isinstance(name, str) or not re.fullmatch(r"[a-f0-9]{64}\.(png|jpg)", name):
            raise panel.Halt("Invalid attachment name")
        path = private(directory(obj["id"]) / name, False)
        with path.open("rb") as stream:
            data = stream.read(clipboard.LIMIT + 1)
        if clipboard.filename(data) != name:
            raise panel.Halt("Attachment changed")
        images.append((name, data))
    return images


def inputs(turns):
    turn = turns[-1]
    data = panel.task_input(turn["question"], [], 48000)
    if turn.get("images"):
        data["attached_images"] = turn["images"]
    if turn["context"]:
        prior = turns[-2]
        evidence = {"question": prior["question"],
                    "replies": [c["reply"] for c in prior["report"]["calls"]]}
        data["files"]["previous-turn.json"] = panel.packed(evidence)
    return data


def request_path(obj):
    key = obj["turns"][-1].get("pending", "")
    if not re.fullmatch("[0-9a-f]{64}", key):
        raise panel.Halt("There is no pending reply")
    return directory(obj["id"]) / ("request-" + key + ".txt")


class Handoff:
    resume = False

    def __init__(self, obj, text):
        self.obj = obj
        self.text = text

    def manual(self, report, raw):
        turn = self.obj["turns"][-1]
        current = report["calls"][-1]
        current["manual"] = True
        if turn.get("pending"):
            key = turn["pending"]
            path = private(request_path(self.obj), False)
            if panel.read_file(path, 100000).encode() != exchange.instructions(raw, key):
                raise panel.Halt("The saved request has changed")
            if self.text is None:
                raise exchange.Pending()
            response = panel.load(self.text)
            if not isinstance(response, dict) or response.pop("request_id", None) != key:
                raise panel.Halt("Reply does not match this request")
            value = panel.packed(response)
            panel.parse_reply(value, current["role"] == "answer")
            self.text = None
            del turn["pending"]
            return value, None
        key = secrets.token_hex(32)
        turn["pending"] = key
        try:
            exchange.write_private(request_path(self.obj), exchange.instructions(raw, key))
        except OSError:
            del turn["pending"]
            raise
        raise exchange.Pending()


def run(obj, cancelled, reply=None, progress=None, next_turn=None, images=(), notify=None):
    with locked(obj):
        if next_turn:
            attach(obj, next_turn, images)
            obj["turns"].append(next_turn)
        elif state(obj) in DONE:
            return
        turn = obj["turns"][-1]
        if bool(turn.get("pending")) != (reply is not None):
            raise panel.Halt("Continue with the matching reply")
        data = inputs(obj["turns"])
        chosen = names(obj["people"])
        previous = turn["report"] or {}
        saved = []
        draft = None
        for i, call in enumerate(previous.get("calls", [])):
            if call["prompt_sha256"] != panel.digest(panel.packet(data, draft)):
                raise panel.Halt("The request changed. Start a new session.")
            if "reply" not in call:
                break
            if i == 0:
                draft = call["reply"]
            saved.append({**call, "restored": True, "prompt_bytes": 0})
        report = panel.plan(data, chosen, None, 48000, draft, resumed=len(saved), interactive=True)
        effort = next((p["effort"] for p in obj["people"] if p["provider"] == "codex"), "low")
        clients = providers.Clients(300, cancelled, effort)
        clients.images = attachments(obj)
        clients.pins.update({k: v for k, v in previous.get("local_models", {}).items()
                             if "ollama:" + k in chosen[:len(saved)]})
        if len(panel.packed(obj).encode()) > MAX_BYTES - 300000:
            raise panel.Halt("Session is full. Start another session.")

        def record(result):
            result["local_models"] = clients.pins
            turn["report"] = result
            save(obj)

        def checkpoint(result):
            record(result)
            if blocked:
                raise panel.Halt(warning)

        def send(agent, raw, first):
            if progress:
                progress(agent)
            try:
                result = clients.send(agent, raw, first)
                if agent.partition(":")[0] == "codex":
                    limits.refresh(records)
                return result
            except providers.UsageLimit:
                obj["usage"]["codex"] = limits.manual(100)
                obj["usage"]["codex"]["source"] = "client error"
                raise

        try:
            pending = chosen[len(saved):]
            waiting = [p["provider"] for p in obj["people"][len(saved) + int(reply is not None):]]
            records = obj["usage"]
            if ("codex" in waiting and
                    time.time() - records.get("codex", {}).get("checked", 0) > 30):
                limits.refresh(records)
            if notify:
                notify(records)
            blocked = [name for name in waiting if limits.level(records.get(name, {})) >= 100]
            warning = "Limit reached for " + ", ".join(blocked) + ". Check usage with U and retry after reset."
            if blocked and not reply:
                raise panel.Halt(warning)
            if pending and not pending[0].startswith("manual:"):
                stop = next((i for i, name in enumerate(pending) if name.startswith("manual:")), len(pending))
                clients.prepare(pending[:stop])
            panel.work(report, data, send, draft, Handoff(obj, reply), saved, checkpoint)
        except exchange.Pending:
            report["state"] = "waiting_for_reply"
        except (panel.Halt, OSError, ValueError, RecursionError) as exc:
            if not report["calls"] and saved:
                report["calls"] = saved
            report.update(state="waiting_for_reply" if turn.get("pending") else "incomplete", error=str(exc))
        record(report)
