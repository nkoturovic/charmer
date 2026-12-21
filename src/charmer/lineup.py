"""The /cm skill: the record is for next time, the agent files are for now."""

import re
from contextlib import suppress
from copy import deepcopy

from charmer import catalog, creds, sessions, util
from charmer.util import CharmerError


def _show(rec, folder):
    text = (folder / "lineup.md").read_text(encoding="utf-8")
    if name := rec["profile"]:
        if f"Profile: {name} ·" in text and not rec["lead"]:
            return text
        summary = f"profile {name}"
    else:
        doc = rec["lineup"]
        slots = {"lead": doc["lead"], **doc.get("agents", {})}
        summary = ", ".join(f"{role}={ref}" for role, ref in slots.items())
    if rec["lead"]:
        summary += f" (lead switched to {rec['lead']})"
    return f"{text}\nNext resume: {summary}"


def request(rec, words):
    from charmer import profiles

    if len(words) != 2 or words[0] not in ("set", "unset", "profile"):
        raise CharmerError("unknown /cm request", "use /cm show, profile NAME, set ROLE=MODEL[:EFFORT] or unset ROLE")
    verb, arg = words
    if verb == "profile":
        rec.update(profile=arg, lineup=None, lead=None, no_subagents=False)
        return profiles.get(arg), None
    slot, sep, ref = arg.partition("=")
    if verb == "set" and not re.fullmatch(r"[a-z0-9.-]+(:[a-z0-9-]+)?", ref):
        raise CharmerError("expected a model", "use /cm set ROLE=MODEL[:EFFORT]")
    doc = deepcopy(profiles.get(rec["profile"])) if rec["profile"] else rec["lineup"]
    doc.pop("seed", None)
    agents = doc.setdefault("agents", {})
    role = "lead" if slot in ("lead", "cm-lead") else "cm-" + slot.removeprefix("cm-")
    if role != "lead" and rec["no_subagents"]:
        raise CharmerError("agents are off in this session", "start a session without --no-subagents")
    if verb == "unset":
        if sep or role not in agents:
            raise CharmerError("expected a bound agent", "choose an agent from /cm show")
        del agents[role]
    elif role == "lead":
        doc["lead"] = ref
        rec["lead"] = None
    else:
        agents[role] = ref
    rec.update(profile=None, lineup=doc)
    return doc, role


def _active(folder, cat, lead):
    # A previous /cm may have saved a different lead or deferred just one agent.
    refs = {}
    for key, model in cat.models.items():
        for effort in [*model["efforts"], None]:
            alias = catalog.alias(catalog.selector(cat, key, effort))
            refs[alias.lower()] = f"{key}:{effort}" if effort else key
    agents = {}
    for path in (folder / ".claude/agents").glob("cm-*.md"):
        header = path.read_text(encoding="utf-8").split("---", 2)[1]
        fields = dict(line.split(": ", 1) for line in header.splitlines() if ": " in line)
        ref = refs[catalog.alias(fields["model"].lower())]
        key = ref.partition(":")[0]
        if fields.get("effort") and cat.models[key]["efforts"]:
            ref = f"{key}:{fields['effort']}"
        agents[path.stem] = ref
    return {"lead": refs[catalog.alias(lead.lower())], "agents": agents}


def _change(rec, folder, words):
    from charmer import profiles, scope

    cat = catalog.load()
    connected = creds.connected(cat)
    switched = rec["lead"]
    previous = None
    with suppress(CharmerError):  # A new profile can replace one that no longer works.
        previous = profiles.for_record(rec, cat, connected).lead
    doc, role = request(rec, words)
    target = profiles.evaluate(doc, cat, connected, rec["profile"])
    later = []
    updated = ""
    if role == "lead":
        later.append(role)
    elif "Agent" in (settings := util.read_json(folder / "settings.json")).get("permissions", {}).get("deny", []):
        if role:
            later.append(role)
    else:
        lead = switched or settings["model"]
        live = _active(folder, cat, lead)
        if previous and previous.effort and catalog.alias(previous.selector.lower()) == catalog.alias(lead.lower()):
            live["lead"] = f"{previous.key}:{previous.effort}"
        agents = live["agents"].copy()
        requested = doc.get("agents", {})
        for agent in [role] if role else sorted(agents.keys() | requested.keys()):
            binding = target.agents.get(agent)
            if agent not in requested:
                agents.pop(agent, None)
            elif binding and binding.provider in connected and binding.selector in settings["availableModels"]:
                agents[agent] = binding.key + (f":{binding.effort}" if binding.effort else "")
            else:
                later.append(agent)
        if agents != live["agents"]:
            profile = None if later else rec["profile"]
            lineup = profiles.evaluate(dict(live, agents=agents), cat, connected, profile)
            rec["generation"] += 1
            scope.rewrite_agents(folder, lineup, cat, rec["generation"])
            updated = (folder / "lineup.md").read_text(encoding="utf-8").rstrip()
    sessions.save(rec)
    if not role:
        later.insert(0, "lead, native agents, workflows and window")
    message = f"Saved: {', '.join(later)}. Applies at the next resume: charmer -r {rec['id']}" if later else ""
    if updated:
        return (f"{updated}\n{message}\nDo not continue earlier agents.\n"
                "Type /reload-plugins to use it; agents already running keep their model.")
    return message or "The agent lineup is unchanged."


def run(request, session_id):
    try:
        from charmer import scope

        if not session_id:
            return "Use /cm inside a charmer session."
        with catalog.lock(), sessions.lock(session_id):
            rec = sessions.load(session_id)
            folder = scope.dir_for(session_id)
            words = request.split()
            text = _show(rec, folder) if words in ([], ["show"]) else _change(rec, folder, words)
        return util.clean(text, newlines=True)
    except CharmerError as exc:
        return util.clean(f"charmer: {exc.message}" + (f". {exc.fix}" if exc.fix else ""))
    except Exception:
        return "charmer: could not read or change this lineup. Exit and resume with charmer -r."
