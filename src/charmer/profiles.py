"""Named profiles, model choices and review assignments."""

from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path

from charmer import catalog, util
from charmer.util import CharmerError, clean

ROLES = util.read_json(Path(__file__).with_name("data") / "roles.json")["roles"]
OPTIONS = {"explore": ("native", "replace", "off"), "plan": ("native", "off"),
           "general_purpose": ("on", "off"), "workflows": ("native", "off")}


@dataclass
class Binding:
    key: str
    effort: str | None
    selector: str
    provider: str
    family: str
    name: str
    context: int


@dataclass
class Lineup:
    lead: Binding
    agents: dict[str, Binding]
    unbound: dict[str, str]
    notes: list[str]
    options: dict
    profile: str | None = None


def names():
    return list(catalog.load().profiles)


def get(name, cat=None):
    profiles = (cat or catalog.load()).profiles
    if name not in profiles:
        raise CharmerError(f"unknown profile: {clean(name)}", "choose a name from charmer profile list")
    return profiles[name]


def _check_new(name):
    if not name.strip() or clean(name) != name:
        raise CharmerError("invalid profile name", "choose a printable name")
    if name in names():
        raise CharmerError(f"profile {clean(name)} already exists", "choose a new name")


def _put(config, name, doc):
    cat = catalog.load()
    # Saving does not require signing in to any provider.
    evaluate(doc, cat, cat.providers)
    config["profiles"][name] = {k: v for k, v in doc.items() if k != "seed"}


def save(name, doc):
    with catalog.edit_config() as config:
        _put(config, name, doc)


@contextmanager
def _with_sessions(name):
    """Change a profile's name and the sessions that follow it together, or change nothing."""
    from charmer import sessions

    def matching(session_id, state):
        rec = {}
        # Nobody can resume a damaged record, so it must not stop the others. Any other error can hide a follower.
        with suppress(CharmerError, UnicodeDecodeError, IsADirectoryError):
            rec = sessions.load(session_id)
        return rec if rec | state == rec else None

    def followers():
        # Not with glob, which takes a folder it cannot read for an empty one.
        paths = sorted(util.private_dir(util.state_dir() / "records").iterdir())
        return [path.stem for path in paths if path.suffix == ".json" and matching(path.stem, follow)]

    def change(ids, old, new):
        for session_id in ids:
            if matching(session_id, old):
                with sessions.lock(session_id):
                    if rec := matching(session_id, old):  # It can have changed before this got the lock.
                        sessions.save(rec | new)

    def write(doc):
        if catalog.config() != doc:
            util.write_json(catalog.config_path(), doc)

    with catalog.lock():
        before, config = catalog.config(), catalog.config()
        follow, changes, moved = dict(profile=name, lineup=None), {}, []
        yield config, changes
        both = dict(before, profiles=before["profiles"] | config["profiles"])
        try:
            # Both names exist until no session follows the old one: not even a crash leaves one without a lineup.
            write(both)
            while changes and (ids := followers()):
                moved += ids
                change(ids, follow, changes)
            catalog.save(config)
        except BaseException:
            write(both)  # The last save can have taken effect before it failed.
            change(moved, changes, follow)
            write(before)
            raise


def remove(name):
    with _with_sessions(name) as (config, changes):
        if name not in config["profiles"]:
            raise CharmerError(f"no editable profile named {clean(name)}", "choose your own profile from charmer profile list")
        doc = config["profiles"].pop(name)
        # Removing your copy of a built-in profile brings the built-in back under the same name.
        if name not in catalog._base_catalog().profiles:
            changes.update(profile=None, lineup=doc)
            if config["settings"]["default_profile"] == name:
                config["settings"]["default_profile"] = None


def copy(src, dst):
    with catalog.edit_config() as config:
        doc = get(src)  # Under the lock: it can have been renamed or removed meanwhile.
        _check_new(dst)
        _put(config, dst, doc)


def rename(src, dst):
    with _with_sessions(src) as (config, changes):
        if get(src).get("seed"):
            raise CharmerError("built-in profiles cannot be renamed", "use charmer profile copy SRC DST")
        _check_new(dst)
        config["profiles"][dst] = config["profiles"].pop(src)
        changes.update(profile=dst)
        if config["settings"]["default_profile"] == src:
            config["settings"]["default_profile"] = dst


def set_default(name):
    if name is not None:
        get(name)
    with catalog.edit_config() as config:
        config["settings"]["default_profile"] = name


def default_name(cat, connected):
    preferred = catalog.config()["settings"]["default_profile"]
    for name in (preferred, "balanced", "claude", "openai", "openrouter", "economy"):
        if name in cat.profiles:
            try:
                _pick("lead", cat.profiles[name].get("lead"), cat, connected)
                return name
            except CharmerError:
                continue
    return None


def disconnected(cat, provider):
    p = cat.providers[provider]
    if p["disabled"]:
        fix = f"run charmer, press c, select {clean(p['name'])} and press Enter to enable it"
    elif p.get("via") == "account":
        pool = "claude" if p["kind"] == "claude-account" else "chatgpt"
        fix = f"charmer providers sign-in {pool}"
    else:
        fix = f"charmer providers set-key {provider}"
    return CharmerError(f"{clean(p['name'])} ({provider}) is not connected", fix)


def _pick(slot, refs, cat, connected):
    refs = refs if isinstance(refs, list) else [refs]
    if not refs or not all(isinstance(ref, str) and ref for ref in refs):
        raise CharmerError(f"{slot} needs a model", "choose MODEL or MODEL:EFFORT from charmer models list")
    choice = None
    for ref in refs:
        key, colon, effort = ref.partition(":")
        try:
            key = catalog.resolve(cat, key)
            model = cat.models[key]
            if slot == "lead" and not model["lead"]:
                raise CharmerError(f"{key} cannot lead a session", "choose a lead from charmer models list")
            if slot != "lead" and effort == "ultracode":
                raise CharmerError(f"only the lead can use ultracode, not {slot}", f"use {key} without :ultracode")
            effort = effort if colon else model["default_effort"]
            selector = catalog.selector(cat, key, effort)
        except CharmerError as exc:
            # Resume can offer another profile for a bad model, not for a missing connection.
            exc.invalid_model = True
            raise
        if not choice and catalog.ready(cat, key, connected):
            family = clean(model["family"]).strip().casefold() or "unknown"
            choice = Binding(key, effort, selector, model["provider"], family, clean(model["name"]), model["context"])
    if not choice and slot == "lead":
        first = catalog.resolve(cat, refs[0].partition(":")[0])
        raise disconnected(cat, cat.models[first]["provider"])
    return choice


def _saved_ref(saved, cat, connected):
    # /model stores a client model id, not a profile reference. Only gateway efforts are in that id.
    for key, model in cat.models.items():
        if not model["lead"] or not catalog.ready(cat, key, connected):
            continue
        for effort in model["efforts"] or [None]:
            selector = catalog.selector(cat, key, effort)
            if catalog.alias(selector.lower()) == catalog.alias(saved.lower()):
                return f"{key}:{effort}" if catalog.effort_rule(cat, key, effort) else key
    return None


def for_record(record, cat, connected):
    name = record["profile"]
    doc = get(name, cat) if name else record["lineup"]
    saved = record["lead"]
    ref = _saved_ref(saved, cat, connected) if saved else None
    if ref:
        # Keep the profile effort for the same lead, even when its model id omits it.
        preferred = None
        with suppress(CharmerError):  # A working switch can outlive the original lead.
            preferred = _pick("lead", doc.get("lead"), cat, connected).key
        if preferred != ref.partition(":")[0]:
            doc = dict(doc, lead=ref)
    lineup = evaluate(doc, cat, connected, name)
    lineup.options["no_subagents"] = record["no_subagents"]
    if saved and not ref:
        lineup.notes.append(f"The previous /model choice is unavailable. Using {lineup.lead.name}.")
    return lineup


def evaluate(doc, cat, connected, profile=None):
    lead = _pick("lead", doc.get("lead"), cat, connected)
    agents, unbound, notes = {}, {}, []
    if not isinstance(doc.get("agents", {}), dict):
        raise CharmerError("agents must be an object", "give one model choice per role")
    for role, refs in doc.get("agents", {}).items():
        if role not in ROLES or role == "cm-lead":
            raise CharmerError(f"unknown agent: {clean(role)}", "choose a role from charmer profile set --help")
        binding = _pick(role, refs, cat, connected)
        if not binding:
            unbound[role] = "no connected provider for this role"
            continue
        agents[role] = binding
        if binding.context < 200000:
            notes.append(f"{role}: {binding.name} has less than 200,000 tokens of context")
    options = {"explore": "replace" if "cm-explorer" in agents else "native", "plan": "native",
               "general_purpose": "off" if agents else "on", "workflows": "native",
               "compact_percent": doc.get("compact_percent"), "no_subagents": doc.get("no_subagents", False)}
    for field, choices in OPTIONS.items():
        if field in doc:
            if doc[field] not in choices:
                raise CharmerError(f"invalid {field} choice", f"choose one of {', '.join(choices)}")
            options[field] = doc[field]
    percent = options["compact_percent"]
    if percent is not None and not (type(percent) is int and 60 <= percent <= 95):
        raise CharmerError("invalid compact_percent", "choose a whole number from 60 to 95")
    lineup = Lineup(lead, agents, unbound, notes, options, profile)
    for author, normal, high in routing(lineup, cat):
        family = (lead if author == "cm-lead" else agents[author]).family
        for reviewer in dict.fromkeys((normal, high)):
            if reviewer in agents:
                other = agents[reviewer].family
                if "unknown" in (family, other):
                    notes.append(f"{author} and {reviewer}: family unknown")
                elif family == other:
                    notes.append(f"{author} and {reviewer}: same-family review ({family})")
    return lineup


def routing(lineup, cat):
    bindings = {"cm-lead": lineup.lead, **lineup.agents}
    plain, strong = "cm-reviewer", "cm-reviewer-strong"
    reviewers = [role for role in (plain, strong) if role in bindings]
    rows = []
    for author in ("cm-implementer-light", "cm-implementer", "cm-implementer-strong", "cm-lead"):
        if author not in bindings:
            continue
        family = bindings[author].family
        different = [role for role in reviewers
                     if family != "unknown" and bindings[role].family not in (family, "unknown")]
        candidates = different or reviewers or ["no reviewer bound"]
        high = candidates[-1]
        normal = candidates[0] if author == "cm-implementer" else high
        if author == "cm-implementer-light" and reviewers:
            normal = "its check"
        rows.append((author, normal, high))
    return rows
