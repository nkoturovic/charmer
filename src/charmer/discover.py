"""Provider model lists, the daily check and signed catalog updates."""

import json
import re
import subprocess
import tempfile
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from charmer import __version__, catalog, creds, gateway, importer, net, update, util
from charmer.util import CharmerError

_CATALOG = "https://raw.githubusercontent.com/nkoturovic/charmer/catalog/catalog.json"
_REGISTRY = "https://raw.githubusercontent.com/router-for-me/models/refs/heads/main/models.json"
_SECTIONS = {"claude-account": "claude", "chatgpt-account": "codex-pro"}
_ERRORS = (CharmerError, OSError, ValueError, TypeError, KeyError, RecursionError)


@dataclass
class Found:
    provider: str
    id: str
    name: str = ""
    context: int | None = None
    efforts: list | None = None
    target: str | None = None
    found: str = ""


def _get(url, headers=None):
    return net.get(url, limit=4 << 20, headers=headers)


def check_stored():
    path = catalog.update_path()
    try:
        if path.exists():
            update.verify_signature(path.read_bytes(), path.with_suffix(".json.sshsig"), namespace="charmer-catalog")
    except (OSError, CharmerError):
        return "Could not verify the signature of the saved model catalog."


def _parse(provider_id, row):
    name = row.get("display_name") or row.get("name") or row["id"]
    fields = ("context_length", "context_window", "max_context_length", "max_input_tokens")
    context = next((row[k] for k in fields if type(row.get(k)) is int and row[k] > 0), None)
    paths = (("reasoning", "supported_efforts"), ("effort", "supported_levels"), ("capabilities", "effort"),
             ("thinking", "levels"), ("think_efforts", "valid_efforts"))
    levels = next((row[g][k] for g, k in paths if isinstance(row.get(g), dict) and k in row[g]), None)
    if isinstance(levels, dict):
        levels = [k for k, v in levels.items() if k != "supported" and (v.get("supported") if isinstance(v, dict) else v)]
    efforts = [util.clean(e) for e in levels] if isinstance(levels, list) else None
    target = row.get("alias_target")
    slug = target.get("slug") if isinstance(target, dict) else None
    return Found(provider_id, row["id"], util.clean(name), context, efforts, util.clean(slug) if slug else None)


def listing(provider_id, cat, registry=None):
    provider = cat.providers[provider_id]
    if section := _SECTIONS.get(provider["kind"]):
        if registry is None:
            registry = {}
        if section not in registry and "error" not in registry:
            try:
                data = json.loads(_get(_REGISTRY))
                for name in _SECTIONS.values():
                    registry[name] = data[name] if name in data else None
            except _ERRORS as exc:
                registry["error"] = exc  # Both accounts share this request and its status.
        if section not in registry:
            raise registry["error"]
        rows = registry[section]
    else:
        spec = provider.get("listing")
        if not spec:
            if "kind" not in catalog.config()["providers"].get(provider_id, {}):
                return []
            # An OpenAI-style address already ends in /v1; an Anthropic-style one does not.
            path = "/models" if provider["kind"] == "openai" else "/v1/models"
            spec = {"url": provider["base_url"].rstrip("/") + path, "auth": "key_name" in provider}
        headers = {}
        if spec["auth"]:
            key = creds.keys()[provider["key_name"]]
            if provider.get("key_header") and spec["url"].startswith(provider["base_url"] + "/"):
                headers = {provider["key_header"]: key, "anthropic-version": "2023-06-01"}
            else:
                headers = {"Authorization": "Bearer " + key}
        data = json.loads(_get(spec["url"], headers))
        if spec["auth"] and key in str(data):
            raise CharmerError("the model list contains the provider key", "check the provider address")
        rows = data["data"] if isinstance(data, dict) else data
    if not isinstance(rows, list):
        raise ValueError
    return [_parse(provider_id, row) for row in rows if isinstance(row, dict)
            and isinstance(row.get("id"), str) and re.fullmatch(r"[!-~]{1,128}", row["id"])]


def listing_error(code):
    return f"could not be read (HTTP {code})" if str(code).isdigit() else "could not be reached"


def test_provider(pid, cat, mode, on_check=None):
    from charmer import profiles
    if pid not in cat.providers:
        raise CharmerError("unknown provider", "charmer providers list")
    if not mode:
        raise profiles.disconnected(cat, pid)
    provider = cat.providers[pid]
    name = util.clean(provider["name"])
    spec = provider.get("listing")
    if not spec and "kind" in catalog.config()["providers"].get(pid, {}):
        spec = {"auth": "key_name" in provider}  # Own servers default to /models.
    if mode != "keyless" and not (spec and spec["auth"]):
        state = "signed in" if mode == "account" else "key set"
        public = spec or provider["kind"].endswith("-account")
        auth = "sign-in" if mode == "account" else "key"
        reason = f"its model list does not use the {auth}" if public else "it has no model list"
        return False, f"{name}: {state}; not checked ({reason})"
    if on_check:
        on_check(name)
    try:
        count = len(listing(pid, cat))
    except (ValueError, TypeError, KeyError):
        fix = "check the provider address and key" if mode == "key" else "check the provider address"
        raise CharmerError(f"could not read the model list for {name}", fix) from None
    listed = f"{count} model{'s' if count != 1 else ''} listed"
    detail = f"reachable, {listed} (no key needed)" if mode == "keyless" else f"connected, {listed}"
    return True, f"{name}: {detail}"


def saved():
    """What the last refresh stored: errors, new models, moved lines, the newest release."""
    return util.read_json(util.state_dir() / "refresh.json", {})


def clear_moved(shown):
    """Forget the moved-lines notice once it was shown, unless a refresh replaced it meanwhile."""
    path = util.state_dir() / "refresh.json"
    with suppress(CharmerError), util.lock(path.with_suffix(".lock"), wait=0):
        doc = saved()
        if doc.pop("moved", None) == shown:
            util.write_json(path, doc)


def mark_viewed(at):
    """The Providers screen has shown what was found up to this refresh, so the card stops announcing it."""
    path = util.state_dir() / "refresh.json"
    with suppress(CharmerError), util.lock(path.with_suffix(".lock"), wait=0):
        doc = saved()
        if doc.get("viewed", "") < at:
            util.write_json(path, dict(doc, viewed=at))


def refresh_in_background():
    with suppress(OSError, CharmerError):
        refresh(schedule=True)


def refresh(force=False, *, schedule=False, progress=None):
    path = util.state_dir() / "refresh.json"
    with util.lock(path.with_suffix(".lock"), wait=0 if schedule else 10):
        state = saved()
        today = util.now()[:10]
        if not force and (state.get("at", "")[:10] == today or not catalog.config()["settings"]["auto_refresh"]):
            return state
        if schedule:
            if state.get("scheduled") != today:
                subprocess.Popen([util.launcher(), "refresh", "--background"], start_new_session=True,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                util.write_json(path, dict(state, scheduled=today))
            return
        cat = catalog.load()
        state.update(at=util.now(), errors={})
        try:
            release = update.check()
            state["release"] = release.version if release else None
        except _ERRORS:
            state["errors"]["release"] = "could not check for updates"
        try:
            raw, sig = _get(_CATALOG), _get(_CATALOG + ".sshsig")
            with tempfile.NamedTemporaryFile(buffering=0) as candidate:
                candidate.write(sig)
                update.verify_signature(raw, candidate.name, namespace="charmer-catalog")
            doc = json.loads(raw)
            serial = doc["serial"]
            if type(serial) is int and isinstance(doc["for"], list) and __version__.rsplit(".", 1)[0] in doc["for"]:
                if serial > cat.serial or (serial == cat.serial and check_stored() is not None):
                    with catalog.lock():  # The user's models must not change between the check and the save.
                        catalog.load(update=doc)  # Saved first, one that clashes with them would stop every command.
                        util.write_private(catalog.update_path().with_suffix(".json.sshsig"), sig)
                        util.write_private(catalog.update_path(), raw)
                    cat = catalog.load()
                    if not importer.needed():  # Applying creates charmer.json, and that would cancel the import.
                        gateway.apply()
        except _ERRORS as exc:
            if getattr(exc, "status", None) != 404:  # 404: no catalog update has been published.
                state["errors"]["catalog"] = "catalog update: " + getattr(exc, "message", "not valid")
        state["catalog_serial"] = cat.serial
        seen = state.setdefault("seen", {})
        targets = state.setdefault("targets", {})
        wires = {(m["provider"], m["wire"]): k for k, m in cat.models.items()}
        pending = {(row["provider"], row["id"]): row for row in state.get("new", [])}
        registry = {}
        connected = creds.connected(cat)
        for index, provider in enumerate(connected, 1):
            if progress is not None:
                progress(provider, index, len(connected))
            try:
                rows = listing(provider, cat, registry)
            except _ERRORS as exc:
                state["errors"][provider] = str(getattr(exc, "status", None) or "unreachable")
                continue
            ids = set(seen.get(provider, []))
            for row in rows:
                key = wires.get((provider, row.id))
                if key and row.target:
                    targets[key] = row.target
                if not key and provider in seen and row.id not in ids:
                    pending[provider, row.id] = dict(vars(row), found=state["at"])
                ids.add(row.id)
            seen[provider] = sorted(ids)
        state["new"] = _still_new(pending.values(), wires)
        # Keep the last list when this request failed: adding an account model needs it.
        state["registry"] = state.get("registry", {}) | {k: rows for k, rows in registry.items() if isinstance(rows, list)}
        current = {k: targets.get(k) if m["floating"] else m["wire"] for k, m in cat.models.items()}
        state["moved"] = {k: [old, current[k]] for k, old in state.get("current", {}).items()
                          if old and current.get(k) and old != current[k]}
        state["current"] = current
        util.write_json(path, state)
        return state


def release_available():
    release = saved().get("release")
    if release and update._newer(release, __version__):
        return release


def _still_new(rows, known):
    """A model is new until it is added, for 30 days at most. Nothing is lost then: the provider still lists it."""
    month = f"{datetime.fromisoformat(util.now()) - timedelta(days=30):%Y-%m-%dT%H:%M:%SZ}"
    return [row for row in rows if (row["provider"], row["id"]) not in known and row["found"] > month]


def news():
    known = {(m["provider"], m["wire"]) for m in catalog.load().models.values()}
    models = (Found(**row) for row in _still_new(saved().get("new", []), known))
    return sorted(models, key=lambda m: m.found, reverse=True)


def unseen(connected):
    viewed = saved().get("viewed", "")
    return [m for m in news() if m.provider in connected and m.found > viewed]


def derive(provider_id, found, cat):
    provider = cat.providers[provider_id]
    slug = re.sub("[^a-z0-9]+", "-", found.id.lower()).strip("-")[:41]
    used = cat.models.keys() | cat.aliases.keys()
    if not slug[:1].isalpha() or slug in used:
        slug = f"{provider_id}-{slug}"[:41]
    key = slug
    number = 1
    while key in used:
        number += 1
        key = slug[:40 - len(str(number))] + f"-{number}"
    own = catalog.config()["models"]
    siblings = [m for m in cat.models.values() if m["provider"] == provider_id]
    author = found.id.lstrip("~").partition("/")[0] + "/"
    sibling = next((m for m in siblings if m["key"] not in own and
                    (provider.get("family") or m["wire"].lstrip("~").startswith(author))), {})
    context = found.context if found.context is not None else sibling.get("context", 200000)
    efforts = found.efforts
    if efforts is None:
        efforts = sibling.get("efforts") or next((m["efforts"] for m in siblings if m["efforts"]), [])
    efforts = catalog.sort_efforts(efforts)
    default = "high" if "high" in efforts else efforts[len(efforts) // 2] if efforts else None
    model = dict(provider=provider_id, wire=found.id, name=found.name or found.id, context=context,
                 efforts=efforts, default_effort=default, lead=context >= 100000, floating=bool(found.target))
    if not provider.get("family"):
        model["family"] = sibling.get("family", "unknown")
    return key, model


def add(provider_id, wire, found=None, registry=None, **overrides):
    found = found or next((m for m in news() if (m.provider, m.id) == (provider_id, wire)), Found(provider_id, wire))
    with catalog.edit_config() as config:
        cat = catalog.load()
        if provider_id not in cat.providers:
            raise CharmerError("unknown provider", "choose a provider from charmer providers list")
        if section := _SECTIONS.get(cat.providers[provider_id]["kind"]):
            def entry_in(lists):
                return next((m for m in lists.get(section) or [] if isinstance(m, dict) and m.get("id") == wire), None)

            entry = entry_in(util.read_json(gateway.binary().parents[2] / "share/charmer/gateway-models.json", {}))
            if not entry:
                entry = entry_in(registry or {}) or entry_in(saved().get("registry", {}))
                if not entry:
                    raise CharmerError("model not in the account model list", "check the ID or run charmer models refresh")
                config["gateway_models"].setdefault(section.split("-")[0], []).append(entry)
            found = _parse(provider_id, entry)
        fields = {k: overrides.pop(k) for k in ("context", "efforts") if k in overrides}
        key, model = derive(provider_id, replace(found, **fields), cat)
        key = overrides.pop("key", key)
        if any(m["provider"] == provider_id and m["wire"] == wire for m in cat.models.values()):
            raise CharmerError("this model is already available", "choose it from charmer models list")
        model.update(overrides)
        catalog.check_model(dict(model, key=key))
        taken = key in cat.models or key in cat.aliases
        used = {catalog.alias(s) for s in catalog.all_selectors(cat, cat.models)}
        cat.models[key] = model
        if taken or any(catalog.alias(s) in used for s in catalog.all_selectors(cat, [key])):
            raise CharmerError("model name already in use", "choose another name with --as")
        config["models"][key] = model
    gateway.apply()
    return key
