"""The launch card and its six destinations. Only the caller starts a session."""

import os
import re
import shlex
import subprocess
import tempfile
from contextlib import suppress
from copy import deepcopy
from datetime import datetime
from pathlib import Path

from charmer import catalog, claude, creds, discover, doctor, gateway, launch, profiles, scope, tui, update, util
from charmer import sessions as records
from charmer.util import CharmerError

ROLES = [role for role in profiles.ROLES if role != "cm-lead"]
STATES = {"ready": "✓ Ready", "attention": "! Attention", "blocked": "✗ Blocked"}


def _error(exc):
    if isinstance(exc, OSError):
        cause = exc.strerror or str(exc)
        return "✗ " + util.clean(f"{cause}: {exc.filename}" if exc.filename else cause)
    return "✗ " + exc.message + (f" · {exc.fix}" if exc.fix else "")


def _choice(title, rows):
    index = tui.choose(title, rows)
    return rows[index] if index is not None else None


def _input(ui, title, prompt, value="", masked=False):
    field = tui.TextInput(value, masked)
    if tui.Dialog(title, prompt, ("Cancel", "Save"), field=field).run(ui) == "Save":
        return field.value


def _cycle(options, value, key):
    step = -1 if key in ("Left", "Shift-Tab") else 1
    if value not in options:  # A profile can hold a value that is no longer offered.
        return options[0]
    return options[(options.index(value) + step) % len(options)]


def _progress(received, size):
    tui.status(f"Downloading {received / 1e6:.1f} of {size / 1e6:.1f} MB")


def _acquire():
    pin = claude.pin()
    tui.status("Checking for a local copy of Claude Code")
    source = next((p for p in claude._local(pin.version) if claude._matches(p, pin)), None)
    if source:
        question = f"Use the verified copy of Claude Code {pin.version} from {source}?"
        action = "Use copy"
    else:
        question = f"Download Claude Code {pin.version} ({pin.size / 1e6:.0f} MB) from downloads.claude.ai?"
        action = "Download"
    if tui.confirm("Get Claude Code", question, action, False):
        with tui.waiting("Getting Claude Code"):
            claude.ensure(source, confirm=lambda _: True, progress=_progress)
        return "✓ Claude Code is ready."


def _update(version):
    with tui.waiting("Checking the update"):
        return update.apply(update.Release(version, None), lambda plan: tui.confirm("Update charmer", plan, "Update", False),
                            progress=_progress)


def _local_time(stamp):
    try:
        return datetime.fromisoformat(stamp).astimezone().strftime("%Y-%m-%d %H:%M")
    except (ValueError, TypeError, OverflowError):  # One damaged record must not hide the others.
        return "unknown"


def _notes(lineup):
    notes, families = [], []
    for note in lineup.notes:
        _, same, family = note.partition(": same-family review (")
        if same:
            families.append(family.removesuffix(")"))
        else:
            notes.append(note.removeprefix("cm-").replace(" and cm-", " and "))
    if families:
        notes.append("Same-family review (" + ", ".join(dict.fromkeys(families)) + ")")
    return notes


def _review(lineup, cat):
    groups = {}
    for author, normal, high in profiles.routing(lineup, cat):
        groups.setdefault((normal, high), []).append(author.removeprefix("cm-"))
    routes = []
    for normal, high in sorted(groups, key=lambda pair: pair[0] == "its check"):
        authors = groups[normal, high]
        route = "checks itself" if normal == "its check" else "→ " + normal.removeprefix("cm-")
        if high != normal:
            route += f" (high stakes: {high.removeprefix('cm-')})"
        routes.append(", ".join(authors) + " " + route)
    return "Review  " + " · ".join(routes)


def _tag(pid, cat, connected):
    mode = connected.get(pid)
    if mode == "account":
        return "sub"
    if mode == "keyless":
        return "local"
    return cat.providers[pid].get("billing") or "api"


def _lineup(lineup, cat, connected):
    lead = lineup.lead
    window = scope.window(lineup, cat, catalog.config()["settings"])
    lines = [f"Lead    {lead.name} · {lead.effort or 'default'} · {lead.provider} ({_tag(lead.provider, cat, connected)})",
             f"Window  {window.tokens:,} tokens · compact at {window.trigger:,}", ""]
    missing = []
    for role in ROLES:
        label = role.removeprefix("cm-")
        if agent := lineup.agents.get(role):
            name = tui._clip(agent.name, 27)
            model = name + " " * (28 - util.cells(name))
            details = f"{model}{agent.effort or 'default':9} {agent.provider} ({_tag(agent.provider, cat, connected)})"
        elif role in lineup.unbound:
            details = "not bound · " + lineup.unbound[role]
        else:
            missing.append(label)
            continue
        lines.append(f"{label:20}{details}")
    if missing:
        lines.append("No agent: " + ", ".join(missing) + " (the lead does this work)")
    return lines + ["", _review(lineup, cat)]


def card(ui=None):
    if ui is None:
        from charmer import cli
        name = cli._default(card=True)
        if tui.confirm("Launch", f"Launch {name}?", "Launch", False):
            return launch.Target(profile=name, interactive=True)
        return None
    name = None
    message = ""
    while True:
        cat, config = catalog.load(), catalog.config()
        connected = creds.connected(cat)
        names = list(cat.profiles)
        if name not in names:
            name = profiles.default_name(cat, connected) or names[0]
        notes, reasons, lines = [], [], []
        action, blocked = "launch", ""
        try:
            lineup = profiles.evaluate(cat.profiles[name], cat, connected, name)
            lines = _lineup(lineup, cat, connected)
            notes.extend(_notes(lineup))
            if count := len(lineup.unbound):
                reasons.append(f"! {count} agent{'s have' if count != 1 else ' has'} no connected provider · c to connect one")
        except CharmerError as exc:
            if exc.message.endswith(" is not connected"):
                action = "connect"
                blocked = (exc.message if connected else "No provider is connected") + " · c opens Providers"
            else:
                action = "edit"
                blocked = exc.message + " · e edits this profile"
        try:
            claude.verify()
        except CharmerError:
            if blocked:
                notes.insert(0, blocked)
            action = "install"
            blocked = f"Claude Code {claude.pin().version} is not installed yet · Enter gets it"
        status = gateway.status()
        if status["state"] == "foreign port":
            taken = f"Another program uses port {config['settings']['port']} · stop it, or o to change the port"
            if blocked:
                notes.insert(0, taken)
            else:
                action, blocked = "settings", taken
        if launch.trust_needed():
            notes.append("Claude Code will ask once to trust charmer's session folder.")
        title = f"{name} · profile {names.index(name) + 1} of {len(names)}"
        keys = {"Enter": action, "Tab": "next", "e": "edit", "p": "profiles", "s": "sessions",
                "c": "providers", "d": "direct", "h": "doctor", "o": "settings", "Esc": "quit",
                "Shift-Tab": "previous profile", "Left": "previous profile", "Right": "next profile"}
        if summary := config.get("imported", {}).get("summary"):
            lines.insert(0, summary + " · i dismiss")
            keys["i"] = "dismiss import notice"
        if pending := status["restart_pending"]:
            reasons.insert(0, f"! {pending} · h then g to restart")
        if version := discover.release_available():
            notes.append(f"charmer {version} is available · u to update")
            keys["u"] = "update"
        if count := len(discover.unseen(connected)):
            notes.append(f"{count} new model{'s' if count != 1 else ''} · c to see {'them' if count != 1 else 'it'}")
        if moved := discover.saved().get("moved"):
            # Shown only once, so where it cannot be missed.
            lines[:0] = [f"{model} is now {new} (was {old})" for model, (old, new) in moved.items()]
        # Attention: Enter would not give you what you set up. News and traits of the chosen models are only notes.
        state = STATES["blocked" if blocked else "attention" if reasons else "ready"]
        if blocked:
            reasons.insert(0, "✗ " + blocked)
        footer = reasons.pop(0) if reasons else ""
        text = "\n".join([*lines, f"Folder  {Path.cwd()}", *reasons, *notes])
        key = ui.show(title, tui.TextView(text), keys, state, message, footer=footer)
        message = ""
        try:
            if moved:
                discover.clear_moved(moved)
            if key in ("Tab", "Shift-Tab", "Left", "Right"):
                name = _cycle(names, name, key)
            elif key == "Enter" and action == "launch":
                return launch.Target(profile=name, interactive=True)
            elif key == "Enter" and action == "install":
                message = _acquire() or ""
            elif key == "e" or key == "Enter" and action == "edit":
                name = _editor(ui, name) or name
            elif key == "c" or key == "Enter" and action == "connect":
                _providers(ui)
            elif key == "p":
                name = _profiles(ui, name) or name
            elif key in ("s", "d"):
                if target := sessions(ui) if key == "s" else direct(ui):
                    return target
            elif key in ("o", "Enter"):
                message = _settings(ui) or ""
                if message:
                    name = None
            elif key == "h":
                _doctor(ui)
            elif key == "u":
                if result := _update(version):
                    return result  # This program is the old version now, and so is the gateway it would restart.
            elif key == "i":
                with catalog.edit_config() as current:
                    current["imported"].pop("summary", None)
        except (CharmerError, OSError) as exc:
            message = _error(exc)
        if key == "Esc":
            return None


def _picker(ui, role, title, current=""):
    cat = catalog.load()
    connected = creds.connected(cat)
    models = [m for m in cat.models.values() if m["provider"] in connected and (role != "lead" or m["lead"])]
    models.sort(key=lambda m: m["provider"])
    if ui is None:
        rows = [f"{m['key']} · {m['name']} · {m['provider']} ({_tag(m['provider'], cat, connected)})" for m in models]
        pick = tui.choose(title, rows, "No models are available. Connect a provider first.")
        return models[pick]["key"] if pick is not None else None
    keys = {"Enter": "launch" if title == "Direct" else "choose", "Left": "less effort", "Right": "more effort"}
    if role != "lead":
        keys["x"] = "unbind"
    efforts = [(m["efforts"] or [None]) + (["ultracode"] if role == "lead" else []) for m in models]
    levels = [m["default_effort"] for m in models]
    saved, _, effort = current.partition(":")
    index = 0
    rows = []
    for i, model in enumerate(models):
        if model["key"] == cat.aliases.get(saved, saved):
            index = i
            if effort in efforts[i]:
                levels[i] = effort
        rows.append((f"{model['provider']} ({_tag(model['provider'], cat, connected)})",
                     model["name"], model["key"], f"{model['context']:,}", levels[i] or "default"))
    items = tui.List(rows, ("Provider", "Model", "Short name", "Context", "Effort"),
                     "No models. Esc, then c to connect.", index)
    while True:
        key = ui.show(title, items, keys)
        i = items.selected
        if key == "Esc":
            return None
        if key == "x":
            return ""
        if i is None:
            continue
        model = models[i]
        if key == "Enter":
            return model["key"] + (f":{levels[i]}" if levels[i] else "")
        levels[i] = _cycle(efforts[i], levels[i], key)
        items.rows[i] = (*rows[i][:-1], levels[i] or "default")


def direct(ui=None):
    if ref := _picker(ui, "lead", "Direct"):
        return launch.Target(lineup={"lead": ref}, interactive=True)


def _profiles(ui, active):
    index = profiles.names().index(active)
    message = ""
    keys = {"Enter": "use", "n": "new", "e": "edit", "r": "rename", "x": "remove", "Space": "default"}
    while True:
        cat = catalog.load()
        connected = creds.connected(cat)
        default = profiles.default_name(cat, connected)
        rows = []
        for name, doc in cat.profiles.items():
            try:
                result = profiles.evaluate(doc, cat, connected)
                lead = f"{result.lead.name} · {result.lead.effort or 'default'}"
                info = f"{len(result.agents)} of {len(ROLES)} agents"
            except CharmerError as exc:
                lead, info = exc.message, ""
                with suppress(CharmerError):
                    lead = "not connected: " + profiles.evaluate(doc, cat, cat.providers).lead.provider
            kind = "seed" if doc.get("seed") else "yours"
            rows.append((name, lead, info, kind, "default" if name == default else ""))
        items = tui.List(rows, index=index)
        key = ui.show("Profiles", items, keys, message=message)
        message = ""
        if key == "Esc":
            return None
        if items.selected is None:
            continue
        index = items.selected
        name = rows[index][0]
        try:
            if key == "Enter":
                return name
            if key == "Space":
                profiles.set_default(name)
                message = f"✓ Default profile: {name}"
            elif key == "e":
                if saved := _editor(ui, name):
                    index = profiles.names().index(saved)
                    message = f"✓ Saved {saved}"
            elif key != "n" and cat.profiles[name].get("seed"):
                message = "! This is a built-in profile. Press n to make your own copy."
            elif key in ("n", "r"):
                new = _input(ui, "New profile" if key == "n" else "Rename profile", f"New name for {name}")
                if new is not None:
                    (profiles.copy if key == "n" else profiles.rename)(name, new)
                    index = profiles.names().index(new)
                    message = f"✓ Saved {new}"
            elif tui.confirm("Remove profile", f'Remove "{name}"? Running sessions keep their lineup.', "Remove"):
                profiles.remove(name)
                message = f"✓ Removed {name}"
        except (CharmerError, OSError) as exc:
            message = _error(exc)


def _json_editor(doc):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "profile.json"
        util.write_json(path, doc)
        try:
            with tui.suspended():
                subprocess.run([*shlex.split(os.getenv("EDITOR") or "vi"), path], check=True)
        except (OSError, subprocess.CalledProcessError, ValueError):
            raise CharmerError("could not edit the profile", "check $EDITOR and try again") from None
        edited = util.read_json(path)
        if not isinstance(edited, dict):
            raise CharmerError("a profile needs a JSON object", "try Ctrl-G again")
        cat = catalog.load()
        profiles.evaluate(edited, cat, cat.providers)
        return edited


def _preference(ref):
    return ", then ".join(ref) if isinstance(ref, list) else ref


def _editor(ui, name):
    if profiles.get(name).get("seed"):
        new = _input(ui, "Copy profile", f"{name} is built in. Name the copy to edit.")
        if new is None:
            return None
        profiles.copy(name, new)
        name = new
    cat = catalog.load()
    original = profiles.get(name, cat)
    doc = deepcopy(original)
    options = {**profiles.OPTIONS, "compact_percent": (None, *range(60, 96, 5))}
    labels = ["Explore", "Plan", "General-purpose agents", "Workflows", "Compact at"]
    slots = ["lead", *ROLES]
    index, message = 0, ""
    while True:
        try:
            result = profiles.evaluate(doc, cat, creds.connected(cat))
            notes, values = _notes(result), result.options
        except CharmerError as exc:
            notes, values = [_error(exc)], doc
        refs = {"lead": doc.get("lead", ""), **doc.get("agents", {})}
        rows = [(role.removeprefix("cm-"), _preference(refs.get(role, "not bound"))) for role in slots]
        rows.extend((label, str(values.get(field) or "default")) for label, field in zip(labels, options))
        rows.extend(("!", note) for note in notes)
        items = tui.List(rows, index=index)
        keys = {"Enter": "change", "Ctrl-S": "save", "Ctrl-G": "edit JSON"}
        try:
            key = ui.show(f"Edit {name}", items, keys, message=message)
            message = ""
            if key == "Esc":
                if doc == original or tui.confirm("Discard changes", f"Discard changes to {name}?", "Discard"):
                    return None
            elif key == "Ctrl-S":
                profiles.save(name, doc)
                return name
            elif key == "Ctrl-G":
                doc = _json_editor(doc)
            else:
                index = items.selected
                if index < len(slots):
                    role = slots[index]
                    ref = refs.get(role, "")
                    choice = _picker(ui, role, rows[index][0], ref[0] if isinstance(ref, list) else ref)
                    if choice == "":
                        doc.get("agents", {}).pop(role, None)
                    elif choice:
                        target = doc if role == "lead" else doc.setdefault("agents", {})
                        target[role] = choice
                elif index < len(slots) + len(options):
                    field = list(options)[index - len(slots)]
                    choices = options[field]
                    doc[field] = _cycle(choices, values.get(field, choices[0]), key)
                else:
                    tui.Dialog("Profile note", rows[index][1]).run(ui)
        except KeyboardInterrupt:
            if doc == original or tui.confirm("Discard changes", f"Discard changes to {name}?", "Discard"):
                raise
        except (CharmerError, OSError) as exc:
            message = _error(exc)


def _resume(ui, rec, action):
    cat = catalog.load()
    connected = creds.connected(cat)
    try:
        lineup = profiles.for_record(rec, cat, connected)
        if rec["lead"] and catalog.alias(rec["lead"].lower()) != catalog.alias(lineup.lead.selector.lower()):
            raise CharmerError("The previous lead is unavailable")
    except CharmerError as exc:
        ready = []
        for name, doc in cat.profiles.items():
            with suppress(CharmerError):
                profiles.evaluate(doc, cat, connected)
                ready.append(name)
        pick = tui.choose(f"{exc.message} · Choose a new lead", [*ready, "Another model"])
        if pick is None:
            return None
        if pick < len(ready):
            rec = dict(rec, profile=ready[pick], lineup=None, lead=None, no_subagents=False)
        elif ref := _picker(ui, "lead", "Choose a lead"):
            rec = dict(rec, profile=None, lineup={"lead": ref}, lead=None)
        else:
            return None
    return launch.Target(action, session=rec, interactive=True)


def _next_lineup(ui, rec):
    names = profiles.names()
    changes = ["Change the lead"] + ([] if rec["no_subagents"] else ["Change one agent"])
    pick = tui.choose("On the next resume", names + changes)
    if pick is None:
        return ""
    if pick == len(names):
        role = "lead"
        lead = (rec["lineup"] or profiles.get(rec["profile"])).get("lead") or ""
        if not (ref := _picker(ui, role, "Choose a lead", lead[0] if isinstance(lead, list) else lead)):
            return ""
    elif pick > len(names):
        label = _choice("Choose an agent", [role.removeprefix("cm-") for role in ROLES])
        if not label:
            return ""
        role = "cm-" + label
        if (ref := _picker(ui, role, label)) is None:
            return ""
    with catalog.lock(), records.lock(rec["id"]):
        current = records.load(rec["id"])
        if pick < len(names):
            profiles.get(names[pick])  # It can have been renamed or removed since it was listed.
            current.update(profile=names[pick], lineup=None, lead=None, no_subagents=False)
        else:
            doc = current["lineup"] or profiles.get(current["profile"])
            doc.pop("seed", None)
            agents = doc.setdefault("agents", {})
            if role == "lead":
                doc["lead"] = ref
                current["lead"] = None  # A new lead replaces an earlier /model choice.
            elif ref:
                agents[role] = ref
            else:
                agents.pop(role, None)
            current.update(profile=None, lineup=doc)
        records.save(current)
    return "✓ Lineup saved. Applies at the next resume."


def sessions(ui=None):
    here, index, message = False, 0, ""
    keys = {"Enter": "resume", "n": "fork", "r": "rename", "x": "forget", "v": "details",
            "e": "next lineup", "Space": "this folder only"}
    while True:
        data = [r for r in records.every() if not here or r["cwd"] == str(Path.cwd())]
        # The details show the whole path; here its end says more than its beginning.
        rows = [("●" if records.running(r) else "○", r["title"] or r["id"][:8],
                 r["profile"] or _preference(r["lineup"]["lead"]), Path(r["cwd"]).name or r["cwd"],
                 _local_time(r.get("last_used"))) for r in data]
        if ui is None:
            pick = tui.choose("Resume a session", ["  ".join(row) for row in rows],
                              "No sessions yet. Start one with charmer.")
            return _resume(ui, data[pick], "resume") if pick is not None else None
        empty = "No sessions yet. Esc goes back; Enter on the card starts one."
        items = tui.List(rows, ("", "Session", "Lineup", "Folder", "Last used"), empty, index)
        key = ui.show("Sessions", items, keys, "This folder" if here else "All folders", message)
        message = ""
        if key == "Esc":
            return None
        if key == "Space":
            here = not here
            continue
        if items.selected is None:
            continue
        index = items.selected
        rec, title = data[index], rows[index][1]
        try:
            if key == "Enter" and records.running(rec):
                message = f"! {title} is running in {rec['cwd']}. Press n to fork it."
            elif key in ("Enter", "n"):
                if target := _resume(ui, rec, "resume" if key == "Enter" else "fork"):
                    return target
            elif key == "r":
                new = _input(ui, "Rename session", "Session title", rec["title"] or "")
                if new is not None:
                    records.rename(rec, new)
                    message = f"✓ Renamed to {new}"
            elif key == "x" and tui.confirm("Forget session", f'Forget "{title}"? The transcript stays.', "Forget"):
                records.forget(rec)
                message = f"✓ Forgot {title}"
            elif key == "e":
                message = _next_lineup(ui, rec)
            elif key == "v":
                cat = catalog.load()
                details = [f"Session ID: {rec['id']}", f"Claude Code session ID: {rec['runtime_id']}",
                           f"Folder: {rec['cwd']}", "Next resume:"]
                try:
                    connected = creds.connected(cat)
                    details.extend(_lineup(profiles.for_record(rec, cat, connected), cat, connected))
                except CharmerError as exc:
                    details.append(_error(exc))
                ui.show(title, tui.TextView("\n".join(details)), {})
        except (CharmerError, OSError) as exc:
            message = _error(exc)


def _submitted(ui, title, form):
    """Whether the user saves the form. Leaving it with changes asks first."""
    while ui.show(title, form, {}) != "Ctrl-S":
        if form.values == form.saved or tui.confirm("Discard changes", "Leave without saving?", "Discard"):
            return False
    return True


def _invalid(form, label, text):
    form.index = list(form.fields).index(label)
    form.errors = {label: text}


def _key_name(provider):
    return provider.upper().replace("-", "_") + "_API_KEY" if provider else ""


class _ProviderForm(tui.Form):
    hints = {"Kind": "API the server understands. Press Space to switch.",
             "URL": "Base address, like http://localhost:8000/v1",
             "Family": "Model family, used to choose an independent reviewer.",
             "Key name": "Name in the key file, not the API key itself."}

    def handle(self, key):
        field = self.fields.get("ID")
        before = field.value if field else ""
        handled = super().handle(key)
        # Follow edits to the ID until the user supplies their own key name.
        if field and before != field.value and self.fields["Key name"].value == _key_name(before):
            self.fields["Key name"] = tui.TextInput(_key_name(field.value))
        return handled


def _provider_form(ui, cat, existing=None):
    if existing:
        provider, source = existing, cat.providers[existing]
    else:
        ids = [p for p in cat.presets if p not in cat.providers]
        pick = tui.choose("Add a provider", [cat.presets[p]["name"] for p in ids] + ["Own endpoint"])
        if pick is None:
            return ""
        provider = ids[pick] if pick < len(ids) else ""
        source = cat.presets.get(provider, {})
    fields = {} if existing else {"ID": provider}
    fields.update({"Name": source.get("name", ""), "Kind": source.get("kind", "openai"),
                   "URL": source.get("base_url", ""), "Family": source.get("family", "unknown"),
                   "Use key": "yes" if source.get("key_name") else "no",
                   "Key name": source.get("key_name", _key_name(provider)), "Key": ""})
    form = _ProviderForm(fields, masked={"Key"}, choices={"Kind": ["openai", "anthropic"], "Use key": ["yes", "no"]})
    while _submitted(ui, "Edit provider" if existing else "New provider", form):
        v = form.values
        provider = v.get("ID", existing)
        doc = dict(source, name=v["Name"], kind=v["Kind"], base_url=v["URL"], family=v["Family"])
        if v["Use key"] == "yes":
            doc["key_name"] = v["Key name"]
        else:
            doc.pop("key_name", None)
        if source.get("base_url") != doc["base_url"] or source.get("key_name") != doc.get("key_name"):
            doc.pop("listing", None)
        if v["Key"]:
            creds.require_human()
            if "key_name" not in doc or not re.fullmatch(creds._VALUE, v["Key"]):
                _invalid(form, "Key", "Select Use key and enter a valid key.")
                continue
        try:
            if not existing and provider in cat.providers:
                raise CharmerError("provider id is already in use")
            catalog.check_provider(dict(doc, id=provider))
            with catalog.edit_config() as config:
                config["providers"][provider] = doc
        except CharmerError as exc:
            labels = {"provider id": "ID", "needs a name": "Name", "family": "Family", "key name": "Key name",
                      "already belongs": "Key name", "conflicts": "Kind"}
            label = next((label for hint, label in labels.items() if hint in exc.message), "URL")
            _invalid(form, label, exc.message)
            continue
        # set_key reloads the gateway, so the new endpoint must be in place first.
        if v["Key"]:
            creds.set_key(doc["key_name"], v["Key"])
        else:
            gateway.apply()
        cat, saved = catalog.load(), f"✓ Saved {provider}."
        if existing:
            return saved
        if provider not in creds.connected(cat):
            return saved + " Press Enter to connect it."
        return _add_model(ui, cat, provider) or saved + " Press a to add a model."
    return ""


def _connect(ui, provider):
    creds.require_human()
    if provider.get("via") == "account":
        pool = creds._POOLS[provider["kind"]]
        if not creds.consent_current(pool):
            consent = creds.consent(pool)
            if not tui.confirm(consent["title"], consent["text"], "I agree"):
                return ""
            creds.record_consent(pool)
        with tui.suspended():
            if not creds.sign_in(pool):
                return "! No sign-in was saved. Press Enter to try again."
    else:
        value = _input(ui, "Set API key", f"API key for {provider['name']} (hidden)", masked=True)
        if value is None:
            return ""
        creds.set_key(provider["key_name"], value)
    daily = "on" if catalog.config()["settings"]["auto_refresh"] else "off"
    return f"✓ Connected. Daily checks for new models are {daily} in Settings."


def _refresh(cat, connected):
    def progress(provider, index, total):
        tui.status(f"Checking {provider}, {index} of {total}")

    with tui.waiting("Checking for updates"):
        state = discover.refresh(force=True, progress=progress)
    failures = []
    for pid, code in state["errors"].items():
        if pid in ("release", "catalog"):
            failures.append("! " + code)
        else:
            auth = code in ("401", "403") and connected.get(pid) != "keyless"
            fix = profiles.disconnected(cat, pid).fix if auth else "u to retry"
            failures.append(f"! {pid} {discover.listing_error(code)} · {fix}")
    count = sum(m.found == state.get("at") for m in discover.news())
    return "\n".join(failures) or f"✓ Checked: {count or 'no'} new model{'s' if count != 1 else ''}."


def _provider_action(ui, key, cat, pid, mode, error):
    p = cat.providers[pid]
    name = p["name"]
    own = "kind" in catalog.config()["providers"].get(pid, {})
    if p["disabled"]:
        if key != "Enter":
            return "! This provider is disabled. Press Enter to enable it."
        with catalog.edit_config() as config:
            config["providers"].setdefault(pid, {})["disabled"] = False
        gateway.apply()
        return f"✓ Enabled {name}"
    if key == "a":
        return _add_model(ui, cat, pid) if mode else f"! Connect {name} first. Press Enter on it."
    if key == "e" and own:
        return _provider_form(ui, cat, pid)
    if key == "x":
        action = "Sign out" if mode == "account" else "Remove key"
        if own and mode == "key":
            action = _choice(name, [action, "Remove provider"])
        elif own:
            action = "Remove provider"
        elif not mode:
            return "! This provider is not connected."
        if action == "Remove provider":
            if tui.confirm(action, f"Remove {name} and its models? Stored keys stay.", "Remove"):
                with catalog.edit_config() as config:
                    del config["providers"][pid]
                    config["models"] = {k: m for k, m in config["models"].items() if m["provider"] != pid}
                gateway.apply()
                return f"✓ Removed {name}"
        elif action and tui.confirm(action, f"{action} for {name}? Its models will be disconnected.", action):
            creds.require_human()
            if mode == "account":
                creds.sign_out(creds._POOLS[p["kind"]])
            else:
                creds.delete_key(p["key_name"])
            return f"✓ Disconnected {name}"
        return ""
    if key == "t":
        with tui.waiting(f"Checking {name}"):
            ok, text = discover.test_provider(pid, cat, mode)
        return ("✓ " if ok else "! ") + text
    if not mode and "via" not in p or key == "e" and p.get("via") != "account":
        return _connect(ui, p)
    buttons = ["Close", "Add model" if mode else "Connect"]
    if "via" in p:
        buttons.append("Use an API key instead" if p["via"] == "account" else "Use the account instead")
    status = "no key needed" if mode == "keyless" else mode or "Not connected"
    url = (p["key"] if p.get("via") == "key" else p).get("base_url")
    key_line = f"Key name: {p['key_name']}" if p.get("via") != "account" and p.get("key_name") else None
    body = "\n".join(filter(None, [pid, status, url, key_line, p.get("notes"), error]))
    choice = tui.Dialog(name, body, buttons, focus=0 if mode else 1).run(ui)
    if choice == "Add model":
        return _add_model(ui, cat, pid)
    if choice == "Connect":
        return _connect(ui, p)
    if choice and choice.startswith("Use"):
        via = "key" if p["via"] == "account" else "account"
        with catalog.edit_config() as config:
            config["providers"].setdefault(pid, {})["via"] = via
        gateway.apply()
        return f"✓ {name} now uses the {via}. Press Enter to connect or see details."
    return ""


def _add_model(ui, cat, pid):
    """Everything the provider lists, new models first. An ID it does not list can be typed."""
    name, message = cat.providers[pid]["name"], ""
    added = {m["wire"] for m in cat.models.values() if m["provider"] == pid}
    models = [m for m in discover.news() if m.provider == pid]
    new = {m.id for m in models}
    listed, registry = [], {}  # An account's list also has what the gateway needs to know about a model.
    with tui.waiting(f"Getting the model list from {name}"):
        try:
            listed = discover.listing(pid, cat, registry)
        except discover._ERRORS as exc:
            message = f"! The list {discover.listing_error(getattr(exc, 'status', None))}."
            if registry:  # Every check keeps an account's list, for when there is no network.
                registry |= discover.saved().get("registry", {})
                with suppress(*discover._ERRORS):
                    listed = discover.listing(pid, cat, registry)
                    message += " This one is from the last check."
    models += [m for m in listed if m.id not in new]
    rows = [(m.name, "added" if m.id in added else f"new {m.found[:10]}" if m.found else "", m.id) for m in models]
    items = tui.List(rows, empty="No model list. Press n to type a model ID.")
    keys = {"Enter": "add", "n": "type an ID"}
    while (key := ui.show(f"{name} · Add model", items, keys, message=message)) != "Esc":
        message = ""
        if key == "Enter":
            found = models[items.selected]
        elif wire := (_input(ui, "Add model", f"Model ID at {name}", items.filter.value) or "").strip():
            found = next((m for m in models if m.id == wire), discover.Found(pid, wire))
        else:
            continue
        if found.id in added:
            message = "! This model is already added."
        elif result := _model_form(ui, cat, pid, found, registry=registry):
            return result
    return ""


def _model_form(ui, cat, pid, found=None, existing=None, registry=None):
    if existing:
        key, model = existing, cat.models[existing]
    else:
        key, model = discover.derive(pid, found, cat)
    fields = {"Name": model["name"], "Context": f"{model['context']:,}", "Efforts": ", ".join(model["efforts"]),
              "Default effort": model["default_effort"] or "", "Can lead": "yes" if model["lead"] else "no"}
    if not existing:
        fields = {"Short name": key, **fields}
        details = "\n".join([f"{pid} · {found.id}", *(f"{k}: {v or 'none'}" for k, v in fields.items())])
        guessed = [what for what, value in (("context", found.context), ("efforts", found.efforts)) if value is None]
        if guessed:
            details += f"\n\nA guess, as the provider does not say: {', '.join(guessed)}."
        action = tui.Dialog("Add model", details, ("Cancel", "Edit", "Add"), focus=2).run(ui)
        if action == "Add":
            return "✓ Added " + discover.add(pid, found.id, found, registry)
        if action != "Edit":
            return ""
    form = tui.Form(fields, choices={"Can lead": ["yes", "no"]})
    while _submitted(ui, f"Edit {key}", form):
        v = form.values
        try:
            changes = dict(name=v["Name"], context=int(v["Context"].replace(",", "")), lead=v["Can lead"] == "yes",
                           efforts=v["Efforts"].replace(",", " ").split(), default_effort=v["Default effort"] or None)
            catalog.check_model(dict(model, key=v.get("Short name", key), **changes))
            if not existing:
                return "✓ Added " + discover.add(pid, found.id, found, registry, key=v["Short name"], **changes)
            with catalog.edit_config() as config:
                config["models"][key].update(changes)
        except ValueError:
            _invalid(form, "Context", "Enter a number of tokens.")
            continue
        except CharmerError as exc:
            labels = {"model key": "Short name", "already in use": "Short name", "needs a name": "Name", "context": "Context",
                      "default effort": "Default effort", "effort": "Efforts", "conflicts": "Efforts"}
            label = next((label for hint, label in labels.items() if hint in exc.message), None)
            if not label:  # Nothing to correct here, or the model is saved and only the gateway reload failed.
                raise
            _invalid(form, label, exc.message)
            continue
        gateway.apply()
        return f"✓ Saved {key}"
    return ""


def _providers(ui):
    index, message = 0, ""
    known = catalog.load()
    start = {m.provider for m in discover.unseen(creds.connected(known))}  # The card said "c to see them".
    while True:
        cat, state, news = catalog.load(), discover.saved(), discover.news()
        start = start or cat.providers.keys() - known.providers.keys()
        known = cat
        connected = creds.connected(cat)
        keys = {"Enter": "open" if connected else "connect", "a": "add model", "n": "new provider", "e": "edit",
                "x": "remove", "t": "test connection", "u": "check for new models"}
        rows, entries = [], []
        errors = {pid: discover.listing_error(code) for pid, code in state.get("errors", {}).items()
                  if pid not in ("release", "catalog")}
        for pid, provider in cat.providers.items():
            mode = connected.get(pid, "disabled" if provider["disabled"] else "not connected")
            if pid in start:
                index, start = len(rows), ()
            new = [m.id for m in news if m.provider == pid and pid in connected]
            notes = [errors.get(pid), f"{len(new)} new: {', '.join(new)}" if new else None]
            rows.append((provider["name"], "no key needed" if mode == "keyless" else mode, " · ".join(filter(None, notes))))
            entries.append((pid, None))
            if pid not in connected:
                continue
            for key, m in cat.models.items():
                if m["provider"] == pid:
                    details = ", ".join(m["efforts"])
                    if m["floating"]:
                        details = "floating → " + state.get("targets", {}).get(key, m["wire"]) + " · " + details
                    rows.append(("  " + m["name"], f"{m['context']:,}" + (" lead" if m["lead"] else ""), details))
                    entries.append((pid, key))
        items = tui.List(rows, index=index)
        key = ui.show("Providers and models", items, keys, message=message)
        message = ""
        if items.selected is not None:
            index = items.selected
        try:
            if key == "Esc":
                discover.mark_viewed(state.get("at", ""))
                return
            if key == "u":
                message = _refresh(cat, connected)
            elif key == "n":
                message = _provider_form(ui, cat)
            elif items.selected is not None:
                pid, model = entries[index]
                if model is None or key in ("a", "t"):
                    message = _provider_action(ui, key, cat, pid, connected.get(pid), errors.get(pid))
                elif key == "Enter":
                    info = cat.models[model]
                    body = [f"{pid} · {info['wire']}", f"Family: {info['family']}", f"Context: {info['context']:,}",
                            "Default effort: " + (info["default_effort"] or "none"), rows[index][2]]
                    tui.Dialog(f"{info['name']} · {model}", "\n".join(filter(None, body))).run(ui)
                elif model not in catalog.config()["models"]:
                    message = "! Built-in models cannot be edited or removed."
                elif key == "e":
                    message = _model_form(ui, cat, pid, existing=model)
                elif tui.confirm("Remove model", f"Remove {model}? Profiles using it will need a new model.", "Remove"):
                    with catalog.edit_config() as config:
                        del config["models"][model]
                    gateway.apply()
                    message = f"✓ Removed {model}"
        except (CharmerError, OSError) as exc:
            message = _error(exc)


def _gateway(ui):
    status = gateway.status()
    action = "Stop" if status["pid"] else "Start"
    labels = {"state": "Status", "pid": "Process ID", "endpoint": "Address", "version": "Version",
              "restart_pending": "Restart needed"}
    body = "\n".join(f"{label}: {status[key]}" for key, label in labels.items() if status.get(key) is not None)
    choice = tui.Dialog("Gateway", body, ("Close", action, "Restart", "Show log")).run(ui)
    if choice == "Show log":
        log = tui.TextView(gateway.logs(100) or "No log yet.")
        log.top = len(log.text)  # Drawing stops at the last page: the newest lines matter.
        ui.show("Gateway log", log, {})
    elif choice in ("Stop", "Restart", "Start"):
        running = [r["title"] or r["id"] for r in records.every() if records.running(r)]
        if choice != "Start" and running:
            question = f"{choice} the gateway? This interrupts: " + ", ".join(running)
            if not tui.confirm(f"{choice} gateway", question, choice):
                return
        tui.status(f"{choice} gateway")
        if choice == "Start":
            gateway.ensure(interactive=True)
        elif choice == "Stop":
            gateway.stop()
        else:
            gateway.restart()


def _doctor(ui):
    while True:
        tui.status("Checking charmer")
        checks = doctor.run()
        text = tui.TextView(doctor.as_text(checks))
        key = ui.show("Doctor", text, {"g": "gateway", "u": "check again"}, STATES[doctor.status(checks)])
        if key == "Esc":
            return
        if key == "g":
            _gateway(ui)


def _lost_keys(settings):
    """What a new key file would disconnect. Read it before it is saved: with a bad one the card could not open again."""
    cat, path = catalog.load(), creds.key_path(settings)
    kept = creds.connected(cat, settings)
    names = ", ".join(cat.providers[pid]["name"] for pid in creds.connected(cat) if pid not in kept)
    cause = "lacks keys in use" if path.exists() else "does not exist yet"
    return f"{path} {cause}. This disconnects {names}. Use it anyway?" if names else ""


def _settings(ui):
    settings = catalog.config()["settings"]
    labels = {"default_profile": "Default profile", "port": "Gateway port", "proxy": "Proxy", "key_file": "Key file",
              "window_ceiling": "Window ceiling", "compact_percent": "Compact at (%)", "review_rounds": "Review rounds",
              "auto_refresh": "Check for models daily", "env_keep": "Keep variables"}
    fields = {label: str(settings[key] or "") for key, label in labels.items()}
    fields["Check for models daily"] = "on" if settings["auto_refresh"] else "off"
    fields["Keep variables"] = ", ".join(settings["env_keep"])
    names = ["", *profiles.names()]
    if fields["Default profile"] not in names:
        names.append(fields["Default profile"])
    form = tui.Form(fields, choices={"Default profile": names, "Check for models daily": ["on", "off"]})
    form.hints = {"Gateway port": "Takes effect when the gateway restarts.",
                  "Proxy": "For provider requests, like http://localhost:8080",
                  "Key file": "Your own file instead: one NAME=value per line",
                  "Window ceiling": "Largest session window, 200,000–800,000 tokens",
                  "Compact at (%)": "How full the window may get, 60–95",
                  "Review rounds": "Most rounds of review the lead asks for, 1–4",
                  "Keep variables": "API key variables sessions may see, like MY_API_KEY"}
    while _submitted(ui, "Settings", form):
        changes, lost, form.errors = {}, "", {}
        try:
            for key, label in labels.items():
                value = form.fields[label].value.strip()
                if key == "env_keep":
                    value = value.replace(",", " ").split()
                elif key == "auto_refresh":
                    value = value == "on"
                elif type(settings[key]) is int:
                    value = int(value.replace(",", ""))
                else:
                    value = value or None
                if value != settings[key]:
                    catalog._check_settings(settings | {key: value})
                    if key == "port":
                        for provider in catalog.load().providers.values():
                            catalog.check_provider(provider, port=value)
                    elif key == "key_file":
                        lost = _lost_keys(settings | {key: value})
                    changes[key] = value
        except (ValueError, CharmerError, OSError) as exc:
            text = exc.strerror if isinstance(exc, OSError) else getattr(exc, "message", "Enter a whole number.")
            _invalid(form, label, text)
            continue
        if lost and not tui.confirm("Key file", lost, "Use it"):
            continue
        with catalog.edit_config() as config:
            config["settings"].update(changes)
        if "port" in changes and gateway.find():
            return "! Saved. Restart the gateway to apply."
        if changes.keys() & {"proxy", "key_file"}:
            gateway.apply()  # The running gateway takes these without a restart.
        return "✓ Settings saved."
