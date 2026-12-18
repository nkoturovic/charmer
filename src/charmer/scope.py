"""The session files read by Claude Code, its hooks and the status line."""

import hashlib
import json
import os
import shlex
from dataclasses import dataclass
from pathlib import Path

from charmer import util
from charmer.util import CharmerError, clean

DATA = Path(__file__).with_name("data")
SKILLS = (
    "batch", "code-review", "commit", "commit-push-pr", "debug", "design-sync", "doctor",
    "fewer-permission-prompts", "init", "keybindings-help", "plugin-authoring", "pr",
    "run-skill-generator", "schedule", "security-review", "simplify", "update-config", "verify",
)


@dataclass
class Window:
    tokens: int
    trigger: int
    percent: int


def dir_for(session_id):
    return util.state_dir() / "scopes" / session_id


def window(lineup, cat, settings):
    tokens = min(settings["window_ceiling"], lineup.lead.context)
    percent = lineup.options["compact_percent"] or settings["compact_percent"]
    # The client reserves 20K for output and 13K for reactive compaction.
    return Window(tokens, min((tokens - 20000) * percent // 100, tokens - 33000), percent)


def picker_models(scope_dir):
    rows = util.read_json(scope_dir / "settings.json")["modelPicker"]["options"]
    return {row["model"].lower().removesuffix("[1m]") for row in rows}


def _models(lineup, cat, connected, tokens):
    from charmer import catalog

    ready = [key for key in sorted(cat.models) if catalog.ready(cat, key, connected)]
    # The client reads the fence once. A later /cm agent outside it silently runs on the lead.
    aliases = {catalog.alias(s) for s in catalog.all_selectors(cat, ready)}
    fence = aliases | {name + "[1m]" for name in aliases}
    lead_provider = cat.providers[lineup.lead.provider]
    if lead_provider["kind"] == "claude-account":
        fence.update(lead_provider.get("passthrough", []))
    rows = {}
    for key in ready:
        model = cat.models[key]
        if not model["lead"] or model["context"] < tokens:
            continue
        efforts = model["efforts"] if key == lineup.lead.key else [model["default_effort"]]
        for effort in efforts or [None]:
            selector = catalog.selector(cat, key, effort)
            if cat.providers[model["provider"]]["kind"] == "claude-account":
                aliases.discard(catalog.alias(selector))
            level = f" · {effort}" if catalog.effort_rule(cat, key, effort) else ""
            label = clean(f"{model['name']}{level} · {model['family']}")
            rows[selector] = {"model": selector, "label": label, "description": f"charmer · {key}"}
    # 2.1.312+ can move even an unknown model's refused turn onto the Claude account.
    capabilities = ";".join(f"{name}=-refusal_fallback" for name in sorted(aliases))
    return sorted(fence), list(rows.values()), capabilities


def client_env():
    from charmer import gateway

    env = {
        "ANTHROPIC_BASE_URL": gateway.base_url(),
        "CLAUDE_CODE_DISABLE_FAST_MODE": "1",  # Fast-mode prefetch sends the helper key off the gateway.
        "CLAUDE_CODE_DISABLE_AGENT_VIEW": "1",  # Background adoption breaks session identity.
        "CLAUDE_CODE_DISABLE_ACCOUNT_DIALOG": "1",  # Gateway users need no client account dialog.
    }
    if any(v and k.upper() in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY") for k, v in os.environ.items()):
        hosts = ["127.0.0.1", "localhost", "::1"]
        for key in ("NO_PROXY", "no_proxy"):
            hosts.extend(h.strip() for h in os.getenv(key, "").split(",") if h.strip())
        env["NO_PROXY"] = env["no_proxy"] = ",".join(dict.fromkeys(hosts))
    return env


def common_env(record, win):
    return client_env() | {
        "CHARMER_MANAGED_ID": record["id"], "CHARMER_SESSION_ID": record["id"],
        "CHARMER_LAUNCH_EPOCH": str(record["epoch"]),
        "CLAUDE_CODE_MAX_CONTEXT_TOKENS": "200000",  # Unknown bare ids otherwise book 1M.
        "CLAUDE_CODE_AUTO_COMPACT_WINDOW": str(win.tokens), "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": str(win.percent),
    }


def _permissions(cwd, options, key_file):
    deny = []
    if options["no_subagents"]:
        deny.append("Agent")
    else:
        if "native" in (options["explore"], options["plan"]):
            deny.extend(f"Agent({name})" for name in ("Explore", "Plan") if options[name.lower()] != "native")
        if options["general_purpose"] == "off":
            deny.append("Agent(general-purpose)")
        deny.extend(("Agent(fork)", "Agent(claude)"))
    # Skill(name) in agent front matter removes the entire Skill tool.
    deny.extend(f"Skill({name})" for name in SKILLS)
    home = util.home()
    resolved = home.resolve()
    # On a linked home the client may match either absolute spelling, regardless of how it expands ~.
    roots = ["~"] if home == resolved else ["~", f"/{home}", f"/{resolved}"]
    for root in roots:
        deny += [f"Edit({root}/.claude/dev-mods/**)", f"Read({root}/.config/charmer/**)",
                 f"Read({root}/.local/share/charmer/**)", f"Read({root}/.config/anthropic/**)",
                 f"Read({root}/.claude/.credentials.json)", f"Edit({root}/.local/state/charmer/**)",
                 f"Edit({root}/.config/charmer/**)"]
    if key_file:
        path = Path(key_file).expanduser().resolve()
        covered = (".config/charmer", ".local/share/charmer", ".config/anthropic")
        if not path.is_relative_to(resolved):
            deny.append(f"Read(/{path})")
        elif not any(resolved / folder in path.parents for folder in covered):
            deny.extend(f"Read({root}/{path.relative_to(resolved)})" for root in roots)
    if "WSL_DISTRO_NAME" in os.environ or "microsoft" in os.uname().release.lower():
        for folder in (".claude", "AppData/Roaming/Anthropic"):
            deny.extend(f"{tool}(//mnt/c/Users/*/{folder}/**)" for tool in ("Read", "Edit"))
    layers = (home / ".claude/settings.json", cwd / ".claude/settings.json", cwd / ".claude/settings.local.json")
    permissions = {"deny": deny}
    # A missing mode otherwise starts some clients in auto mode.
    if not any(util.read_json(path, {}).get("permissions", {}).get("defaultMode") for path in layers):
        permissions["defaultMode"] = "default"
    return permissions


def _settings(record, lineup, cat, connected, win, settings):
    from charmer import catalog

    fence, rows, capabilities = _models(lineup, cat, connected, win.tokens)
    env = common_env(record, win)
    for key in ("opus", "sonnet", "fable"):
        if key in cat.models and catalog.ready(cat, key, connected):
            env[f"ANTHROPIC_DEFAULT_{key.upper()}_MODEL"] = catalog.selector(cat, key)
    # Background requests use Haiku even outside the fence.
    haiku = next((b for b in lineup.agents.values() if b.key == "haiku"), lineup.lead)
    env.update({
        "ANTHROPIC_DEFAULT_HAIKU_MODEL": _selector(haiku, win.tokens),
        "DISABLE_AUTO_COMPACT": "0", "CLAUDE_CODE_DISABLE_1M_CONTEXT": "0",
        "CLAUDE_CODE_DISABLE_EXPLORE_INHERIT_CAP": "1",  # Explore otherwise caps a Fable lead to Opus.
        "CLAUDE_CODE_WORKFLOW_SUBAGENT_MODEL": "inherit",  # 2.1.296+ overrides agent front matter.
        "CLAUDE_CODE_AUTO_MODE_MODEL": "",  # Clear the classifier override.
        "CLAUDE_CODE_FORK_SUBAGENT": "0",  # Headless sessions default to fork agents.
        "CLAUDE_CODE_SEND_FEEDBACK": "false", "CLAUDE_CODE_MODEL_CAPABILITIES": capabilities,
        # A capacity-only watchdog cuts retries from 300 to 10.
        "CLAUDE_CODE_RETRY_WATCHDOG": "1", "CLAUDE_CODE_RETRY_WATCHDOG_SCOPE": "",
    })
    launcher = shlex.quote(util.launcher())
    hooks = {}
    for event, verb in (("SessionStart", "start"), ("PreModelSwitch", "premodel"), ("PostModelSwitch", "postmodel")):
        command = f"{launcher} hook {verb} --id {record['id']} --epoch {record['epoch']}"
        hook = {"type": "command", "command": command, "timeout": 5}
        if verb == "premodel":
            hook.update(timeout=15, onFailure="block")  # A failed hook otherwise allows the switch.
        hooks[event] = [{"hooks": [hook]}]
    options = lineup.options
    return {
        # The helper key already rules out claude.ai connectors; this stops the client's warning about it.
        "apiKeyHelper": f"{launcher} token", "disableClaudeAiConnectors": True,
        "autoCompactEnabled": True, "availableModels": fence,
        "model": lineup.lead.selector, "modelPicker": {"options": rows, "replaceBuiltInOptions": True},
        "disableAllHooks": False, "hooks": hooks, "env": env,
        "disableWorkflows": options["workflows"] == "off" or options["no_subagents"],
        "workflowSizeGuideline": "medium", "workflowKeywordTriggerEnabled": False, "worktree": {"baseRef": "head"},
        "permissions": _permissions(Path(record["cwd"]), options, settings["key_file"]),
    }


def _selector(binding, tokens):
    # A smaller agent must compact in the 200K class: the window is process-wide.
    return binding.selector.removesuffix("[1m]") if binding.context < tokens else binding.selector


def _agent(role, binding, tokens):
    from charmer.profiles import ROLES

    spec = ROLES[role]
    suffix = " Managed cm session: if a selected cm-* type is unavailable, stop; never substitute a generic agent."
    description = json.dumps(spec["description"] + suffix, ensure_ascii=False)
    lines = ["---", f"name: {role}", f"description: {description}", f"model: {_selector(binding, tokens)}"]
    if binding.effort:
        lines.append(f"effort: {binding.effort}")
    if spec["isolation"]:
        lines.append(f"isolation: {spec['isolation']}")
    if spec["disallowed_tools"]:
        lines.append("disallowedTools: " + ", ".join(spec["disallowed_tools"]))
    return "\n".join(lines + ["---", "", (DATA / spec["prompt_file"]).read_text()])


def _lineup(lineup, cat, generation, tokens, rounds):
    from charmer import profiles

    def show(b):
        return f"{b.name} · {b.effort or 'default'} · {b.family} · `{_selector(b, tokens)}`"

    providers = sorted({b.provider for b in (lineup.lead, *lineup.agents.values())})
    name = lineup.profile or ("custom" if lineup.agents or lineup.unbound else "direct")
    lines = [f"# charmer lineup (lineup_generation {generation})", "",
             f"Profile: {clean(name)} · window {tokens} · providers: {', '.join(providers)}",
             "", "## Lead", show(lineup.lead), "", "## Agents"]
    lines.extend(f"- `{role}`: {show(b)}" for role, b in lineup.agents.items())
    lines.extend(f"not bound: {role} ({reason})" for role, reason in lineup.unbound.items())
    lines += ["", "## Review routing", "| Author | Normal | High stakes |", "|---|---|---|"]
    lines.extend("| " + " | ".join(row) + " |" for row in profiles.routing(lineup, cat))
    lines += [f"Review rounds: at most {rounds}", *lineup.notes, "", "## Rules"]
    rules = util.read_json(DATA / "texts.json")["lineup_rules"]
    lines.extend(f"- {rule.format(generation=generation)}" for rule in rules)
    data = ("\n".join(lines) + "\n").encode()
    if len(data) > 16384:
        raise CharmerError("the lineup exceeds 16,384 bytes", "shorten the profile or model names")
    return data


def _write_agents(folder, lineup, cat, generation, tokens, rounds):
    data = _lineup(lineup, cat, generation, tokens, rounds)
    agents = folder / ".claude/agents"
    for role, binding in lineup.agents.items():
        util.write_private(agents / f"{role}.md", _agent(role, binding, tokens))
    for path in agents.glob("cm-*.md"):
        if path.stem not in lineup.agents:
            path.unlink()
    util.write_private(folder / "lineup.md", data)
    util.write_private(folder / "lineup.gen", f"{generation} {hashlib.sha256(data).hexdigest()[:12]}\n")


def rewrite_agents(scope_dir, lineup, cat, generation):
    from charmer import catalog

    env = util.read_json(scope_dir / "settings.json")["env"]
    tokens = int(env["CLAUDE_CODE_AUTO_COMPACT_WINDOW"])
    _write_agents(scope_dir, lineup, cat, generation, tokens, catalog.config()["settings"]["review_rounds"])


def write(record, lineup, cat, connected):
    from charmer import catalog

    folder = dir_for(record["id"])
    settings = catalog.config()["settings"]
    win = window(lineup, cat, settings)
    doc = _settings(record, lineup, cat, connected, win, settings)
    _write_agents(folder, lineup, cat, record["generation"], win.tokens, settings["review_rounds"])
    launcher = shlex.quote(util.launcher())
    util.write_private(folder / ".claude/skills/cm/SKILL.md", f"""---
name: cm
description: Show or change this charmer session's agent lineup (/cm, /cm profile NAME, /cm set AGENT=MODEL[:EFFORT], /cm unset AGENT)
argument-hint: "profile NAME · set AGENT=MODEL[:EFFORT] · unset AGENT"
disable-model-invocation: true
allowed-tools: Bash({launcher} lineup:*)
---
!`{launcher} lineup '$ARGUMENTS'`
""")
    options = lineup.options
    native = ("all agents off" if options["no_subagents"] else
              f"Explore: {options['explore']}, Plan: {options['plan']}, general-purpose: {options['general_purpose']}")
    lead = (DATA / "prompts/cm-lead.md").read_text()
    util.write_private(folder / "lead.md", lead + f"""
## Session lineup
Read `{folder / 'lineup.md'}` for the current lineup and review routing.
Native agents: {native}. Fork and claude agents are disabled.
Context window: {win.tokens} tokens; compaction trigger: {win.trigger}.
Follow the highest lineup_generation. After a change, ask for `/reload-plugins` and spawn fresh agents.
For `/model`, press `s` for this session only. Enter also changes plain `claude`.
Session {record['id']}. Resume with `charmer -r {record['id']}`.
For a problem with charmer itself, run `charmer doctor` and give the user its fixes to run.
""")
    util.write_json(folder / "settings.json", doc, compact=True)
    return folder
