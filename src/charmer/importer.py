"""Read charmer 2's files once. Leave them in place for rollback."""

import hashlib
import os
import socket
import subprocess
import sys
from collections import Counter
from contextlib import suppress
from pathlib import Path

from charmer import catalog, gateway, util
from charmer.util import CharmerError


# 2.6.1's own profiles. A file written before 2.6.1 recorded digests is still untouched when it matches one.
SHIPPED = {
    "balanced": "324cef0a018ce79356d84c0105f6f764894473b3eba1d0d0f80bde2baac5a034",
    "claude": "21a82e9187554f0f349f388794a0bb2cdff2b84abe4338716a26e362cc191142",
    "direct": "3c24d975659217430445c9a2fa21d419b2684e6fbe3ff27db8d7765b057bf2fd",
    "economy": "3a97637fc07f88a90afd9065b850658d0cfc5bb8077f51315de6546f6d4fa658",
    "max": "5a59aefe74613420c73ba62b6766bffefd804825de04b7f73149f073d36575ba",
    "openai": "a0d8f3f2a81b2643e3f1b9a00ed4d460cb86f1bf09c4c17e5fd2f95549446234",
    "openrouter": "9eb359e3bb1249a4e3436c5e364c75032e24fbee7d7e9d99dec0bf8681cf13a4",
}


def needed():
    return not (util.config_dir() / "charmer.json").exists()


def _old_root(name, default):
    root = Path(os.getenv(name, ""))
    return root / "charmer" if root.is_absolute() else default


def _free_port():
    with socket.socket() as sock:
        for port in range(18317, 18337):
            with suppress(OSError):
                sock.bind((gateway.HOST, port))
                return port
    raise CharmerError("no free gateway port", "free a port from 18317 to 18336")


def _profile(doc, bindings):
    def slot(value):
        if "use" in value:
            value = bindings[value["use"]]
        return f"{value.get('key') or value['model']}:{value['effort']}"

    profile = dict(doc["native_agents"], lead=slot(doc["lead"]),
                   agents={role: slot(value) for role, value in doc["agents"].items()})
    profile.update({k: doc[k] for k in ("workflows", "description") if k in doc})
    percent = doc.get("settings_overrides", {}).get("compaction_percent") or doc["lead"].get("compaction", {}).get("percent")
    if percent:
        profile["compact_percent"] = percent
    return profile


def _record(old, bindings):
    applied = old["applied"]
    target = old.get("pending", old)
    profile = target["profile"] if target["follow"] else None
    applied["lead"].update(old.get("lead_target", {}))
    return dict(version=5, id=old["managed_id"], runtime_id=old["runtime_session_id"], epoch=old.get("launch_epoch", 0),
                generation=old["lineup_generation"], cwd=old["cwd"], title=old.get("title"), profile=profile,
                lineup=None if profile else _profile(target.get("document") or applied, bindings),
                lead=None, no_subagents=applied["no_subagents"], forked_from=old["forked_from"],
                created=old["created_at"], last_used=old["last_seen_at"])


def _provider(name, doc, cat, new, skipped):
    providers, models = {}, {}
    if p := doc.get("provider"):
        if p.get("headers"):
            skipped.append(f"{name} headers")
        provider = dict(name=p["display"], kind=p["kind"].partition("-")[0],
                        base_url=p["base_url"], family=p["independence_family"])
        auth = p["auth"]
        if auth["kind"] != "none":
            if provider["base_url"].lower().startswith("http://"):
                skipped.append(f"{name}: use https, or no key")
                return
            provider["key_name"] = auth["secret_ref"].removeprefix("env:")
        if auth["kind"] == "header":
            provider["key_header"] = "x-api-key"
        if listing := p.get("listing"):
            provider["listing"] = dict(url=listing["url"], auth=listing["auth"] != "none")
        catalog.check_provider(dict(provider, id=name), new["settings"]["port"])
        if name in cat.providers:
            key = provider.get("key_name")
            provider = {"key_name": key} if key and key != cat.providers[name].get("key_name") else {}
        providers[name] = provider
    elif name not in cat.providers:
        raise KeyError(name)
    for key, line in doc["lines"].items():
        context = line["context"]["declared_tokens"]
        model = dict(provider=name, wire=line["wire_model"], name=line["display"], context=context,
                     efforts=list(line["efforts"]), default_effort=line["default_effort"],
                     lead=context >= 100000 and "lead" in line.get("capabilities", ["lead"]))
        if "family" in line:
            model["family"] = line["family"]
        catalog.check_model(dict(model, key=key))
        models[key] = model
    # Take a file whole or not at all, and only if the result still loads.
    catalog.load(dict(new, providers=new["providers"] | providers, models=new["models"] | models))
    new["providers"].update(providers)
    new["models"].update(models)


def run():
    if not needed():
        return {}
    home = util.config_dir()
    cfg = _old_root("XDG_CONFIG_HOME", home)
    state = _old_root("XDG_STATE_HOME", util.state_dir())
    skipped, kept = [], []

    def skip(path):
        skipped.append("session record" if path.parent.name == "sessions" else path.name)

    def read(source, **fields):
        try:
            doc = util.read_json(source, {})
            if not isinstance(doc, dict):
                raise ValueError
            if fields:
                changes = {dest: doc[src] for src, dest in fields.items() if src in doc}
                catalog._check_settings(new["settings"] | changes)
                new["settings"].update(changes)
            return doc
        except (OSError, ValueError, CharmerError):
            skip(source)
            return {}

    with catalog.edit_config() as new:
        if not needed():
            return {}
        legacy = (home / "config.yaml").exists() or (home / "api-key").exists()
        endpoint = read(home / "endpoint.json", port="port", proxy_url="proxy")
        if "port" not in endpoint:
            new["settings"]["port"] = 8317 if legacy else _free_port()
        settings = read(cfg / "settings.json", compaction_percent="compact_percent", review_round_cap="review_rounds")
        choices = read(cfg / "choices.json", default_profile="default_profile", window_ceiling="window_ceiling",
                       session_env_keep="env_keep")
        pointer = read(home / "secret-file.json", path="key_file")
        bindings = read(cfg / "bindings.json").get("bindings", {})
        seeds = read(cfg / "profiles/.seed-digests.json").get("seeds", {})
        # 2.6.1 kept its gateway inputs under HOME even with separate XDG folders.
        ledger_dir = cfg if (cfg / "operator-ledger.json").exists() else home
        ledger = read(ledger_dir / "operator-ledger.json")
        declarations = cfg / "providers.d" if (cfg / "providers.d").exists() else home / "providers.d"
        folders = (cfg / "profiles", declarations, state / "sessions")
        paths = [path for folder in folders for path in sorted(folder.glob("[!.]*.json"))]
        if ledger.get("routes"):
            skipped.append("route approvals")
        if ledger.get("admissions") or settings.get("admitted_lines"):
            skipped.append("admissions")
        if (state / "operator-evidence.json").exists():
            skipped.append("qualification evidence")
        if not any((legacy, endpoint, settings, choices, pointer, bindings, seeds, ledger, paths, skipped)):
            return {}
        cat = catalog.load()
        sessions = 0
        for path in paths:
            name, doc = path.stem, read(path)
            if not doc:
                continue
            try:
                if path.parent == declarations:
                    _provider(name, doc, cat, new, skipped)
                elif path.parent.name == "profiles":
                    digest = hashlib.sha256(util.dump_json(doc, compact=True).rstrip().encode()).hexdigest()
                    # An untouched built-in profile is replaced by charmer 3's own, unless charmer 3 has none by that name.
                    untouched = digest == SHIPPED.get(name) or seeds.get(name, {}).get("digest") == "sha256:" + digest
                    if name in cat.profiles and untouched:
                        continue
                    new["profiles"][name] = _profile(doc, bindings)
                    if name in cat.profiles:
                        kept.append(name)
                elif doc["version"] == 4 and doc["managed_id"] == name:
                    dest = util.state_dir() / "records" / path.name
                    if not dest.exists():
                        util.write_json(dest, _record(doc, bindings))
                        sessions += 1
                else:
                    skip(path)
            except (KeyError, TypeError, AttributeError, CharmerError):
                skip(path)
        providers = new["providers"]
        count = len(providers)
        for name in cat.providers.keys() | providers.keys():
            if ledger.get("transport_choices", {}).get(name) == "api-key":
                providers.setdefault(name, {})["via"] = "key"
            if settings.get("providers", {}).get(name, {}).get("enabled") is False:
                providers.setdefault(name, {})["disabled"] = True
        counts = dict(profile=len(new["profiles"]), provider=count, model=len(new["models"]), session=sessions)
        text = ", ".join(f"{n} {kind}{'s' if n != 1 else ''}" for kind, n in counts.items())
        text += " imported from charmer 2.6.1"
        if skipped:  # Many unreadable session records become one entry.
            text += "; skipped: " + ", ".join(f"{n} {name}s" if n > 1 else name for name, n in Counter(skipped).items())
        if kept:  # Removing an edited copy is the user's choice: say what it deletes.
            text += (f". Kept your own {', '.join(kept)} instead of the built-in; "
                     "charmer profile rm NAME deletes yours and brings the built-in back")
        new["imported"] = {"from": "2.6.1", "at": util.now(), "summary": util.clean(text)}
    print(new["imported"]["summary"], file=sys.stderr)
    return new["imported"]


def takeover(interactive, yes=False):
    state = _old_root("XDG_STATE_HOME", util.state_dir())
    active = [util.clean(p.parent.name) for p in (state / "scopes").glob("*/settings.json")
              if util.session_pid(p.parent) and "charmer-gateway-token" in util.read_json(p).get("apiKeyHelper", "")]
    warning = ""
    if util.read_json(state / "gateway/persistence-hold.json", {}).get("holds"):
        warning = "charmer 2 recorded an unsaved sign-in refresh; after the switch a provider may ask you to sign in again."
    if active and not yes:
        message = "These sessions were started by charmer 2 and will lose their models: " + ", ".join(active)
        fix = "Exit them and resume them with charmer -r."
        if not interactive:
            raise CharmerError(message + ". " + warning, fix)
        from charmer import tui
        if not tui.confirm("Switch the gateway now?", f"{message}. {fix} {warning}", "Switch"):
            return False
    elif warning:
        print(warning, file=sys.stderr)
    _disable_unit()
    old = gateway.find()
    if old and old.kind == "charmer2":
        gateway.terminate(old)
    return True


def _disable_unit():
    unit = util.home() / ".config/systemd/user/charmer-gateway.service"
    if not unit.is_file():
        return

    def systemctl(*args):
        command = ["systemctl", "--user", *args, unit.name]
        return subprocess.run(command, capture_output=True).returncode == 0

    try:
        enabled = systemctl("is-enabled")
        active = systemctl("is-active")
    except FileNotFoundError:
        return
    if not (enabled or active):
        return  # Nothing to change, and nothing a later rollback should restore.
    # Save what rollback must restore before changing either state.
    with catalog.edit_config() as config:
        config.setdefault("imported", {}).update(unit_disabled=enabled, unit_stopped=active)
    systemctl("disable", "--now")
