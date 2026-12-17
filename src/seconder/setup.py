# SPDX-License-Identifier: MIT
"""Guided provider selection. Sign-in belongs to the selected client."""
import re
import webbrowser

from . import panel, providers, sessions
from .screen import ask, header, one, paint, text

LABEL = {"codex": "Codex", "claude": "Claude", "gemini": "Gemini", "grok": "Grok", "ollama": "Ollama"}


def select(raw):
    tokens = (raw.strip().lower() or "1 2").replace(",", " ").split()
    options = list(LABEL)
    chosen = [options[int(t) - 1] if t in ("1", "2", "3", "4", "5") else t for t in tokens]
    if len(chosen) not in range(2, 7) or any(t not in LABEL for t in chosen):
        raise panel.Halt("Choose two to six providers in order, for example 1 2")
    if any(chosen.count(t) > 1 and t != "ollama" for t in chosen):
        raise panel.Halt("Only Ollama can appear twice. Choose distinct local models.")
    return chosen


def pick(label, values, default):
    raw = ask(f"{label} [{default}]") or default
    if raw in values:
        return raw
    if raw.isascii() and raw.isdigit() and len(raw) <= 3 and 1 <= int(raw) <= len(values):
        return values[int(raw) - 1]
    raise panel.Halt("Choose one of the listed options")


def catalog(client):
    try:
        result = client.invoke("codex", [client.paths["codex"], "debug", "models", "--bundled"], quick=True)
        models = panel.load(b"\n".join(result.lines))["models"]
        options = {}
        for entry in models:
            model = entry.get("slug", "")
            if entry.get("visibility") != "list" or not re.fullmatch(r"[a-zA-Z0-9][\w.-]{0,79}", model):
                continue
            levels = [item["effort"] for item in entry.get("supported_reasoning_levels", [])
                      if item.get("effort") in sessions.EFFORTS]
            if levels:
                options[model] = levels
        return options
    except (panel.Halt, AttributeError, TypeError, KeyError, ValueError):
        return {}


def signin(name, client):
    if name == "codex":
        try:
            client.check_login("codex")
        except panel.Halt:
            if ask("Start official Codex sign-in? [y/N]").lower() != "y":
                raise panel.Halt("Codex needs a ChatGPT login")
            if providers.login("codex"):
                raise panel.Halt("Codex sign-in stopped")
            client.check_login("codex")
        text("Signed in through the Codex CLI.", "32")
        return catalog(client)
    if name == "ollama":
        tags = list(providers.local_models(client.ollama()))
        if not tags:
            raise panel.Halt("Install a local model and start Ollama first")
        text("Local Ollama models found. No sign-in needed.", "32")
        return tags
    url = sessions.SITES[name]
    text(f"Sign in at {url} or in your own {LABEL[name]} client.")
    text("You transfer the request and reply yourself. Seconder cannot check this login.", "2")
    answer = ask("O Open website   Enter Already signed in   Q Back").lower()
    if answer == "o":
        if not webbrowser.open_new_tab(url):
            text("Open the address above in your browser.")
        answer = ask("Press Enter after signing in, or Q to go back").lower()
    if answer:
        raise panel.Halt("Setup cancelled")
    return None


def configure(name, options, used):
    manual = name in sessions.SITES
    if name == "ollama":
        tags = [tag for tag in options if tag not in used]
        if not tags:
            raise panel.Halt("Choose a different installed local model")
        for i, tag in enumerate(tags, 1):
            text(f"{i:2}  {one(tag)}")
        model = pick("Model", tags, tags[0])
        used.add(model)
        text("Local inference uses thinking off.", "2")
        effort = "default"
    else:
        if manual:
            text("Choose the model and effort in the official client. These preferences are reminders.")
            model = ask("Model label [provider default]")
            levels = ["default", *sessions.EFFORTS]
        else:
            text("Bundled Codex models. Availability depends on your account.", "2")
            choices = ["default", *options]
            for i, value in enumerate(choices, 1):
                text(f"{i:2}  {value}")
            model = ask("Model number or exact ID [1]") or "1"
            if model.isdigit():
                if not model.isascii() or len(model) > 3 or not 1 <= int(model) <= len(choices):
                    raise panel.Halt("Choose a listed number or enter a model ID")
                model = choices[int(model) - 1]
            if model == "default":
                model = ""
            levels = options.get(model, list(sessions.EFFORTS))
        text("    ".join(f"{i} {value}" for i, value in enumerate(levels, 1)), "36")
        effort = pick("Effort", levels, levels[0])
    return {"provider": name, "model": model, "effort": effort}


def wizard():
    header("New session", "1 / 3    Providers     ·     Sign in     ·     Models")
    for i, (name, label) in enumerate(LABEL.items(), 1):
        kind = ("Manual reply" if name in sessions.SITES else
                "ChatGPT plan   ·   automatic" if name == "codex" else "Local models   ·   automatic")
        print("  " + paint(str(i), "1;36") + "   " + paint(f"{label:<10}", "1") + kind)
    print()
    text("First choice writes the answer. The rest review it independently.")
    text("Choose in order, e.g. 1 3 4. For two local models choose 5 5.", "2")
    text("Sign in only in provider apps. Never enter passwords or keys here.", "33")
    raw = ask("Providers [1 2]   Q Back")
    if raw.lower() in ("q", "/quit"):
        return None
    chosen = select(raw)
    header("Sign in", "2 / 3    Each provider keeps its own login")
    available = []
    for i, name in enumerate(chosen, 1):
        print("\n " + paint(f"{i} / {len(chosen)}   {LABEL[name]}", "1;36"))
        available.append(signin(name, providers.Clients(300, [])))
    header("Models and effort", "3 / 3    Press Enter to use each default")
    people, used = [], set()
    for i, (name, options) in enumerate(zip(chosen, available)):
        role = "Reviewer" if i else "Author"
        print("\n " + paint(f"{role}   /   {LABEL[name]}", "1;36"))
        people.append(configure(name, options, used))
    sessions.names(people)
    return people
