"""The model catalog and the user's charmer.json."""

import ipaddress
import re
import uuid
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from itertools import chain
from pathlib import Path
from urllib.parse import urlsplit

from charmer import __version__, util
from charmer.util import CharmerError

SETTINGS_DEFAULTS = {
    "default_profile": None, "port": 18317, "proxy": None, "key_file": None,
    "window_ceiling": 800000, "compact_percent": 90, "review_rounds": 2,
    "auto_refresh": True, "env_keep": [],
}
_ID = r"[a-z][a-z0-9-]{0,40}"
_EFFORTS = ("low", "medium", "high", "xhigh", "max")
_METADATA = {
    "metadata", "metadata.google.internal", "metadata.goog", "100.100.100.200",
    "fd00:ec2::254", "fd20:ce::254", "fd00:c1::a9fe:a9fe", "fd00:a9fe:a9fe::1",
    "fd00:42::42", "fd00:ec2::23", "fd00:100::100:200",
}


@dataclass
class Catalog:
    providers: dict[str, dict]
    models: dict[str, dict]
    aliases: dict[str, str]
    presets: dict[str, dict]
    profiles: dict[str, dict]
    codex: dict[str, str]
    serial: int
    gateway_models: dict[str, list]


def _require(ok, message):
    if not ok:
        raise CharmerError(util.clean(message), "check the entry in ~/.config/charmer/charmer.json")


def _matches(pattern, value):
    return isinstance(value, str) and re.fullmatch(pattern, value)


def _check_id(label, value):
    _require(_matches(_ID, value), f"invalid {label} {value}: use 1–41 lowercase letters (a-z), digits (0-9) "
                                   "or hyphens, starting with a letter")


def _url(value):
    _require(_matches(r"[!-~]+", value) and not any(c in value for c in "?#\\"),
             "a URL cannot contain spaces, a query or a fragment")
    try:
        url = urlsplit(value)
        _require(url.hostname and url.port != 0 and not url.netloc.endswith(":"), "a URL needs a valid host and port")
    except ValueError:
        raise CharmerError("invalid host or port", "check the URL in charmer.json") from None
    _require(url.username is None, "a URL cannot contain a username or password")
    return url


def _check_settings(settings):
    for name, low, high in (("port", 1024, 65535), ("window_ceiling", 200000, 800000),
                            ("compact_percent", 60, 95), ("review_rounds", 1, 4)):
        _require(type(settings[name]) is int and low <= settings[name] <= high,
                 f"{name} must be a whole number from {low} to {high}")
    if settings["proxy"] is not None:
        url = _url(settings["proxy"])
        _require(url.scheme in ("http", "https", "socks5", "socks5h") and url.port and not url.path,
                 "proxy needs a scheme, host and port, for example http://localhost:8080")
    path = settings["key_file"]
    _require(path is None or _matches(r"(?:~)?/.+", path), "key_file must start with / or ~/")
    keep = settings["env_keep"]
    _require(isinstance(keep, list) and all(_matches(r"[A-Z][A-Z0-9_]*", k) for k in keep),
             "env_keep must list uppercase environment variable names")
    _require(isinstance(settings["auto_refresh"], bool), "auto_refresh must be true or false")
    profile = settings["default_profile"]
    _require(profile is None or _matches(r".+", profile), "default_profile needs a profile name")


def config_path():
    return util.config_dir() / "charmer.json"


def config():
    doc = util.read_json(config_path(), {})
    _require(isinstance(doc, dict) and doc.setdefault("version", 1) == 1, "expected charmer.json version 1")
    for section in ("settings", "consents", "providers", "models", "profiles", "gateway_models"):
        _require(isinstance(doc.setdefault(section, {}), dict), f"{section} must be an object")
    doc["settings"] = dict(SETTINGS_DEFAULTS, env_keep=[]) | doc["settings"]
    _check_settings(doc["settings"])
    return doc


def lock():
    """For every change to charmer.json, for saving an update that was checked against it, and for giving a session a
    profile, which must not be renamed or removed meanwhile. Take it before a session's lock, never after."""
    return util.lock(util.config_dir() / "charmer.json.lock")


def save(doc):
    """The caller holds the lock."""
    _check_settings(doc["settings"])
    load(doc)  # Never save a file that would not load: the user could only repair it by hand.
    util.write_json(config_path(), doc)


@contextmanager
def edit_config():
    with lock():
        doc = config()
        doc.setdefault("server_id", str(uuid.uuid4()))
        yield doc
        save(doc)


def _endpoint(value, keyed, port):
    url = _url(value)
    host = url.hostname
    _require(url.port != port, "a provider cannot use the gateway's port")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        labels = host.split(".")
        _require(all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels)
                 and not re.fullmatch(r"[0-9]+|0x[0-9a-f]+", labels[-1]), "invalid provider host")
        local = "." not in host or host.endswith((".lan", ".local", ".home.arpa", ".internal"))
    else:
        if address.version == 6:
            address = address.ipv4_mapped or address
        host = str(address)
        _require(not (address.is_link_local or address.is_unspecified or address.is_multicast or "%" in host),
                 "a provider needs a reachable unicast address")
        local = address.is_loopback or address.is_private
    _require(host not in _METADATA, "a cloud metadata service cannot be a provider")
    _require(url.scheme == "https" or (url.scheme == "http" and not keyed and local),
             "providers need HTTPS unless they are local and use no key")
    return url.scheme, url.hostname, url.port or (443 if url.scheme == "https" else 80)


def check_provider(doc, port=None):
    _require(isinstance(doc, dict) and _matches(r".+", doc.get("name")), "a provider needs a name")
    if "id" in doc:
        _check_id("provider id", doc["id"])
    for field in ("family", "notes", "key_header"):
        if field in doc:
            _require(_matches(r".+", doc[field]), f"provider {field} must be text")
    if "billing" in doc:
        _require(doc["billing"] in ("api", "plan"), "provider billing must be api or plan")
    for field in ("strip", "passthrough"):
        values = doc.get(field, [])
        _require(isinstance(values, list) and all(_matches(r"[!-~]+", v) for v in values),
                 f"{field} must be a list of names")
    if port is None:
        port = config()["settings"]["port"]
    kind = doc.get("kind")
    _require(isinstance(doc.get("disabled", False), bool), "disabled must be true or false")
    if kind in ("claude-account", "chatgpt-account"):
        _require(doc.get("via", "account") in ("key", "account"), "choose account or key")
        route = doc.get("key")
        _require(isinstance(route, dict) and route.get("name"), "missing account key details")
        key = doc.get("key_name", route["name"])
    else:
        _require(kind in ("anthropic", "openai"), "provider kind must be anthropic or openai")
        _require("via" not in doc and "key" not in doc, "only account providers can switch between an account and a key")
        route = doc
        key = doc.get("key_name")
    if kind != "openai" or "key_name" in doc:
        _require(_matches(r"[A-Z][A-Z0-9_]{2,63}", key),
                 "a key name needs 3–64 uppercase letters, digits or underscores, starting with a letter")
        _require(not key.startswith(("ANTHROPIC_", "CLAUDE_", "CHARMER_")),
                 "a key name cannot start with ANTHROPIC_, CLAUDE_ or CHARMER_")
    origin = _endpoint(route.get("base_url"), bool(key), port)
    if "listing" in doc:
        listing = doc["listing"]
        _require(isinstance(listing, dict) and isinstance(listing.get("auth"), bool), "listing needs auth: true or false")
        _require(not listing["auth"] or key, "this model list needs a key")
        target = _endpoint(listing.get("url"), bool(key), port)
        _require(not listing["auth"] or target == origin,
                 "a model list that uses a key must use the provider's scheme, host and port")
    return origin


def check_model(doc):
    _require(isinstance(doc, dict) and _matches(r".+", doc.get("name")), "a model needs a name")
    if "key" in doc:
        _check_id("model key", doc["key"])
    _check_id("provider id", doc.get("provider"))
    _require(_matches(r"[!-~]{1,128}", doc.get("wire")),
             "use a model ID of 1–128 printable ASCII characters without spaces")
    if "family" in doc:
        _require(_matches(r".+", doc["family"]), "model family must be text")
    context = doc.get("context")
    _require(type(context) is int and context > 0, "model context must be a positive whole number")
    for field in ("lead", "floating"):
        _require(isinstance(doc.get(field, False), bool), f"{field} must be true or false")
    _require(not doc.get("lead") or context >= 100000, "a lead needs at least 100,000 tokens of context")
    efforts = doc.get("efforts", [])
    _require(isinstance(efforts, list) and all(_matches(_ID, e) and e != "ultracode" for e in efforts),
             "list the model's effort names without ultracode, which is a lead option")
    _require(doc.get("default_effort") in (efforts or [None]), "the default effort must be one the model offers")


def _providers(cat, user):
    # Reserve built-in key names before any overrides, even when the owner changes its key name.
    owners = {}
    providers = {}
    for name, doc in chain(cat.providers.items(), user["providers"].items()):
        _require(isinstance(doc, dict), f"provider {name} must be an object")
        if name in providers:
            _require(doc.keys() <= {"via", "key_name", "disabled"}, f"cannot replace built-in provider {name}")
            doc = providers[name] | doc
        doc = dict(doc, id=name)
        doc.setdefault("disabled", False)
        origin = check_provider(doc, user["settings"]["port"])
        if "key" in doc:
            doc.setdefault("via", "account")
            doc.setdefault("key_name", doc["key"]["name"])
            doc["key"] = dict(doc["key"], name=doc["key_name"])
        if key := doc.get("key_name"):
            owner, bound = owners.setdefault(key, (name, origin))
            if bound != origin:
                raise CharmerError(f"key {key} already belongs to {owner}", f"choose another key name for {name}")
        providers[name] = doc
    cat.providers = providers


def sort_efforts(efforts):
    return sorted(dict.fromkeys(efforts), key=lambda e: (_EFFORTS.index(e) if e in _EFFORTS else 9, e))


def _models(cat, custom):
    shipped = {}
    for key, doc in cat.models.items():
        check_model(doc)
        shipped[doc["provider"], doc["wire"]] = key
    for key, doc in custom.items():
        _check_id("model key", key)
        check_model(doc)
        target = shipped.get((doc["provider"], doc["wire"]))
        if key == target:
            continue
        _require(key not in cat.models and key not in cat.aliases, f"model key {key} is already in use")
        if target:
            cat.aliases[key] = target
        else:
            cat.models[key] = doc
    used = set()
    for key, doc in cat.models.items():
        provider = cat.providers.get(doc["provider"])
        _require(provider, f"unknown provider for {key}: {doc['provider']}")
        doc["key"] = key
        doc.setdefault("family", provider.get("family", "unknown"))
        doc["efforts"] = sort_efforts(doc.get("efforts", []))
        doc.setdefault("default_effort", None)
        doc.setdefault("lead", False)
        doc.setdefault("floating", False)
        names = {alias(s) for s in all_selectors(cat, [key])}
        _require(used.isdisjoint(names), f"{key} conflicts with another model name at the gateway")
        used.update(names)


def update_path():
    return util.state_dir() / "catalog.json"


def _base_catalog(update=None):
    data = util.read_json(Path(__file__).parent / "data/catalog.json")
    # discover stores an update only after its signature verified, and doctor checks it again; checking here too
    # would put ssh-keygen on the /cm path.
    update = update or util.read_json(update_path())
    release = ".".join(__version__.split(".")[:2])
    if update and update["serial"] > data["serial"] and release in update.get("for", []):
        data["serial"] = update["serial"]
        for section in ("providers", "models", "aliases", "presets", "profiles", "codex", "gateway_models"):
            data[section].update(update.get(section, {}))
    return Catalog(**data)


def load(user=None, update=None):
    """The catalog with the user's charmer.json applied. Either document can be a candidate to check before saving it."""
    cat = _base_catalog(update)
    user = deepcopy(user) if user else config()
    _providers(cat, user)
    _models(cat, user["models"])
    for profile in cat.profiles.values():
        profile["seed"] = True
    for name, profile in user["profiles"].items():
        _require(isinstance(profile, dict), f"profile {name} must be an object")
        profile.pop("seed", None)
        cat.profiles[name] = profile
    for pool, entries in user["gateway_models"].items():
        _require(pool in cat.gateway_models and isinstance(entries, list) and all(isinstance(e, dict) for e in entries),
                 f"invalid model list for {pool}")
        cat.gateway_models[pool].extend(entries)
    return cat


def resolve(cat, key):
    for _ in range(8):
        if key not in cat.aliases:
            break
        key = cat.aliases[key]
    if key not in cat.models:
        raise CharmerError(f"unknown model: {util.clean(key)}", "choose a model from charmer models list")
    return key


def ready(cat, key, connected):
    provider = cat.models[resolve(cat, key)]["provider"]
    return provider in connected and not cat.providers[provider]["disabled"]


def effort_rule(cat, key, effort):
    model = cat.models[resolve(cat, key)]
    kind = cat.providers[model["provider"]]["kind"]
    if effort in (None, "ultracode"):
        effort = model["default_effort"]
    if effort is None:
        return None
    if effort not in model["efforts"]:
        raise CharmerError(f"{key} does not offer {util.clean(effort)} effort", "choose an effort from charmer models list")
    if kind == "chatgpt-account":
        return "codex", "reasoning.effort", effort
    if kind == "anthropic":
        return "claude", "output_config.effort", effort
    return None


def selector(cat, key, effort=None):
    key = resolve(cat, key)
    model = cat.models[key]
    rule = effort_rule(cat, key, effort)
    if cat.providers[model["provider"]]["kind"] == "claude-account":
        name = model["wire"]
    else:
        name = f"charmer-{key}" + (f"-{rule[2]}" if rule else "")
    return name + ("[1m]" if model["context"] > 200000 else "")


def alias(selector):
    return selector.removesuffix("[1m]")


def all_selectors(cat, keys):
    names = []
    for key in keys:
        efforts = cat.models[resolve(cat, key)]["efforts"] or [None]
        names.extend(selector(cat, key, effort) for effort in efforts)
    return list(dict.fromkeys(names))
