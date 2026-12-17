# SPDX-License-Identifier: MIT
"""Guided provider selection. Sign-in belongs to the selected client."""
import re
import webbrowser

from . import panel, providers, sessions
from .composer import Draft, compose
from .picker import Back, choose
from .screen import header

LABEL = {"codex": "Codex", **{key: label for key, (label, _) in sessions.WEB.items()},
         "ollama": "Ollama", "other": "Other provider"}


def provider_options():
    keys = ["codex", "claude", "gemini", "grok", "ollama"]
    keys.extend(k for k in LABEL if k not in keys)
    modes = {"codex": "ChatGPT plan", "ollama": "Local models"}
    return {k: f"{LABEL[k]:<19}  {modes.get(k, 'Manual reply')}" for k in keys}


def custom(title, description):
    value = Draft()
    if compose("seconder  /  " + title + "\n\n" + description, value, "Use a model name only.",
               "Model name   Enter Continue   Esc Back", images=False) == "back":
        raise Back
    return value.value.strip()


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


def signin(name, client, role="Author", model=""):
    title = LABEL[name] + ("   ·   " + model if model else "")
    progress = "Providers    ›    Sign in    ›    Models\n\n" + role + "   ·   "
    if name == "codex":
        try:
            client.check_login("codex")
            options = {"current": "Use signed-in ChatGPT plan", "login": "Sign in through Codex"}
        except panel.Halt:
            options = {"login": "Sign in through Codex", "check": "Check my login again"}
        action = choose(title, progress + "Automatic\n\nUse your own ChatGPT plan.", options,
                        note="Sign in only in the official Codex client.")
        if action == "login":
            header("Codex sign-in")
            if providers.login("codex"):
                raise panel.Halt("Codex sign-in stopped")
        if action != "current":
            client.check_login("codex")
        return catalog(client)
    if name == "ollama":
        choose(title, progress + "Local\n\nNo account or sign-in needed.",
               {"local": "Use installed Ollama models"})
        tags = list(providers.local_models(client.ollama()))
        if not tags:
            raise panel.Halt("Install a local model and start Ollama first")
        return tags
    if name == "other":
        choose(title, progress + "Manual reply\n\nSign in through the provider's own app.",
               {"client": "Use my signed-in client"}, note="Only a model label is saved. Never enter credentials.")
        return None
    url = sessions.SITES[name]
    intro = progress + f"Manual reply\n\nSign in with {LABEL[name]} in your browser or use your own client.\n{url}"
    options = {"browser": f"Open {LABEL[name]} in browser", "client": "Use my signed-in client"}
    note = "Seconder cannot verify this login. You bring the reply back."
    if choose(title, intro, options, note=note) == "browser":
        opened = webbrowser.open_new_tab(url)
        hint = "Complete sign-in in your browser." if opened else "Open " + url + " in your browser."
        choose(title, progress + "Manual reply\n\n" + hint, {"done": "I have signed in"}, note=note)
    return None


def account_menu(people=None):
    if not people:
        key = choose("Sign in", "Choose a provider. No task will be sent.", provider_options())
        signin(key, providers.Clients(300, []), "Provider")
        return
    choices = {str(i): LABEL[p["provider"]] + "    " + (p["model"] or "Default model")
               for i, p in enumerate(people)}
    index = int(choose("Sign in", "Choose a model to open its provider's sign-in.", choices))
    item = people[index]
    signin(item["provider"], providers.Clients(300, []), "Reviewer" if index else "Author", item["model"])


def configure(name, options, used):
    title = LABEL[name] + "   /   Model"
    if name == "ollama":
        tags = [tag for tag in options if tag not in used]
        if not tags:
            raise panel.Halt("Choose a different installed local model")
        model = choose(title, "Installed models   ·   Thinking off", {tag: tag for tag in tags})
        used.add(model)
        effort = "default"
    else:
        manual = name in sessions.MANUAL
        description = ("Select these settings in your client. Seconder stores reminders only." if manual
                       else "Bundled Codex models. Availability depends on your account.")
        choices = {"": "Provider default"}
        if not manual:
            choices.update({slug: slug for slug in options})
        choices["*"] = "Enter a model label" if manual else "Enter an exact model ID"
        model = "*" if name == "other" else choose(title, description, choices)
        if model == "*":
            model = custom(title, "Name your provider and model." if name == "other" else description)
        levels = ["default", *sessions.EFFORTS] if manual else options.get(model, sessions.EFFORTS)
        effort = choose(LABEL[name] + "   /   Effort", (model or "Provider default") + "\n" + description,
                        {level: level.capitalize() for level in levels})
    return {"provider": name, "model": model, "effort": effort}


def wizard():
    options = provider_options()
    initial = ["codex", "claude"]
    while True:
        try:
            chosen = choose("New session", "Providers    ›    Sign in    ›    Models\n\n"
                            "Select an author and at least one reviewer.", options, initial=initial,
                            extra_local=True, note="Sign in only in the provider's own app.")
        except Back:
            return None
        initial = list(chosen)
        if chosen.count("ollama") == 2:
            initial[len(chosen) - 1 - chosen[::-1].index("ollama")] = "local2"
        available = {}
        try:
            for i, name in enumerate(chosen):
                if name not in available:
                    available[name] = signin(name, providers.Clients(300, []), "Reviewer" if i else "Author")
            used = set()
            people = [configure(name, available[name], used) for name in chosen]
            sessions.names(people)
            return people
        except Back:
            continue
