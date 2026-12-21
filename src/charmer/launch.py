"""Plan a managed launch without writes, then start the owned client."""

import os
import re
import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path

from charmer import catalog, creds, gateway, profiles, scope, util
from charmer.util import CharmerError, clean

BLOCKED = {
    "--model", "--effort", "--agent", "--agents", "--session-id", "--resume", "--fork-session",
    "--session-began-as-copy", "--name", "--settings", "--disallowedTools", "--disallowed-tools",
    "--plugin-dir", "--plugin-url", "--fallback-model", "--continue", "--disable-slash-commands",
    "--autocompact", "--system-prompt-snapshot", "--system-prompt", "--append-system-prompt",
    "--append-system-prompt-file",
}
UNSET = {
    # An inherited token outranks the helper and freezes gateway authentication.
    "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_USE_GATEWAY",
    "CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR", "CLAUDE_CODE_API_KEY_FILE_DESCRIPTOR",
    "ANTHROPIC_DEFAULT_FABLE_MODEL", "ANTHROPIC_DEFAULT_HAIKU_MODEL", "ANTHROPIC_DEFAULT_OPUS_MODEL",
    "ANTHROPIC_DEFAULT_SONNET_MODEL", "CLAUDE_CODE_SUBAGENT_MODEL", "CLAUDE_CODE_SUBAGENT_MODEL_FORCE",
    "CLAUDE_CODE_WORKFLOW_SUBAGENT_MODEL", "CLAUDE_CODE_AUTO_MODE_MODEL", "CLAUDE_CODE_FORK_SUBAGENT",
    "CLAUDE_CODE_RETRY_WATCHDOG_SCOPE", "CLAUDE_CODE_MODEL_CAPABILITIES", "CLAUDE_CODE_MAX_OUTPUT_TOKENS",
    "CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY", "CLAUDE_CODE_AUTO_COMPACT_WINDOW", "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE",
    "CLAUDE_CONFIG_DIR", "CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH", "CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS",
    "CLAUDE_CODE_DISABLE_EXPLORE_PLAN_AGENTS", "CLAUDE_CODE_DISABLE_WORKFLOWS", "CLAUDE_CODE_DISABLE_EXPLORE_INHERIT_CAP",
    # Host switches can suppress hooks or reuse a parent session's identity.
    "CLAUDE_CODE_SESSION_BEGAN_AS_COPY", "CLAUDE_CODE_HOST_OWNED_CONFIG_DIR", "CLAUDE_CODE_PERSONAL_HOOKS_OFF",
    "CLAUDE_CODE_DISABLE_NESTED_SESSION_ID", "CLAUDE_CODE_EFFORT_LEVEL", "DISABLE_AUTO_COMPACT", "DISABLE_COMPACT",
    "MAX_THINKING_TOKENS", "CLAUDE_CODE_DISABLE_THINKING", "CLAUDE_CODE_DISABLE_ADAPTIVE_THINKING",
    "CLAUDE_CODE_COORDINATOR_FORCE_WORKER_INHERIT_MODEL", "CLAUDE_CODE_DISABLE_1M_CONTEXT",
    "CLAUDE_CODE_DISABLE_UNKNOWN_MODEL_WINDOW_ENFORCEMENT",
}
# Both the background updater and in-session updates can change the user's install.
UPDATES_OFF = {"DISABLE_AUTOUPDATER": "1", "DISABLE_UPDATES": "1"}


@dataclass
class Target:
    action: str = "new"
    profile: str | None = None
    lineup: dict | None = None
    session: dict | None = None
    cwd: Path | None = None
    no_subagents: bool = False
    interactive: bool = False


@dataclass
class Plan:
    argv: list[str]
    env: dict[str, str]
    cwd: Path
    record: dict
    notes: list[str]
    action: str
    interactive: bool
    cat: catalog.Catalog
    lineup: profiles.Lineup


def _environment(cat, settings):
    keys = {p.get("key_name") for p in (*cat.providers.values(), *cat.presets.values())}
    if settings["env_keep"]:
        # A user override can hide a shipped key name, but cannot make it safe to inherit.
        shipped = util.read_json(scope.DATA / "catalog.json")["providers"]
        keys.update(p.get("key_name") or p.get("key", {}).get("name") for p in shipped.values())
    env = {}
    for name, value in os.environ.items():
        if name in UNSET or name in keys or name.upper() == "MANAGEMENT_PASSWORD":
            continue
        if name.endswith("_API_KEY") and name not in settings["env_keep"]:
            continue
        env[name] = value
    return env | UPDATES_OFF


def prepare(target, passthrough):
    from charmer import claude, sessions

    for arg in passthrough:
        flag = arg.partition("=")[0]
        if flag in BLOCKED or arg == "-c" or arg.startswith(("-n", "-r")):
            raise CharmerError(f"charmer sets {clean(flag)}", "remove it from the Claude Code arguments")
    if target.action == "new":
        if not target.profile and not target.lineup:
            raise CharmerError("a new session needs a profile or model", "use charmer --profile NAME or charmer direct MODEL")
        record = sessions.new(target.cwd or Path.cwd(), target.profile, target.lineup, target.no_subagents)
    elif target.action == "fork":
        if "CHARMER_MANAGED_ID" in os.environ or "CLAUDECODE" in os.environ:
            raise CharmerError("cannot fork inside a session", "run charmer -r SESSION --fork in a separate terminal")
        record = sessions.fork_of(target.session)
    else:
        record = target.session.copy()
    if target.profile and target.action != "new":
        record.update(profile=target.profile, lineup=None, lead=None, no_subagents=False)
    record["epoch"] += 1
    cwd = Path(record["cwd"])
    folder = scope.dir_for(record["id"])
    cat = catalog.load()
    connected = creds.connected(cat)
    try:
        lineup = profiles.for_record(record, cat, connected)
    except CharmerError as exc:
        if target.action != "new" and not target.profile and getattr(exc, "invalid_model", False):
            fork = " --fork" if target.action == "fork" else ""
            raise CharmerError(exc.message, f"charmer -r {target.session['id']}{fork} --profile NAME") from None
        raise
    lead, options = lineup.lead, lineup.options
    label = record["profile"] or ("custom" if lineup.agents or lineup.unbound else f"direct:{lead.key}")
    name = f"cm:{clean(label)}" + (f"@{clean(cwd.name)[:24]}" if cwd.name else "")
    argv = [str(claude.path())]
    if target.action != "new":
        argv += ["--resume", target.session["runtime_id"]]
    if target.action == "fork":
        argv.append("--fork-session")
    if target.action != "resume":
        argv += ["--session-id", record["id"]]
    argv += ["--name", name, "--settings", str(folder / "settings.json"), "--model", lead.selector]
    if lead.effort:
        off = options["workflows"] == "off" or options["no_subagents"]
        argv += ["--effort", "xhigh" if off and lead.effort == "ultracode" else lead.effort]
    argv += ["--add-dir", str(folder), "--append-system-prompt-file", str(folder / "lead.md")]
    if record["forked_from"]:  # Otherwise the client reuses the parent's prompt until compaction.
        argv += ["--system-prompt-snapshot", "off"]
    settings = catalog.config()["settings"]
    env = _environment(cat, settings) | scope.common_env(record, scope.window(lineup, cat, settings))
    env.update(CHARMER_GATEWAY="1", CLAUDE_CODE_RESUME_HINT_COMMAND="charmer")
    if options["no_subagents"] or "native" not in (options["explore"], options["plan"]):
        env["CLAUDE_CODE_DISABLE_EXPLORE_PLAN_AGENTS"] = "1"
    interactive = target.interactive and not any(arg in ("-p", "--print") for arg in passthrough)
    return Plan(argv + list(passthrough), env, cwd, record, lineup.notes, target.action, interactive, cat, lineup)


def describe(plan):
    return "\n".join(clean(line) for line in (f"Folder: {plan.cwd}", shlex.join(plan.argv), *plan.notes))


def trust_needed():
    projects = util.read_json(util.home() / ".claude.json", {}).get("projects", {})
    folder = util.state_dir() / "scopes"
    return not any(projects.get(str(p), {}).get("hasTrustDialogAccepted") is True for p in (folder, *folder.parents))


def trust_step():
    from charmer import claude, tui

    message = ("Claude Code asks once whether to trust charmer's session folder. charmer opens Claude Code there now. "
               "Choose 'Yes, I trust this folder', then type /exit.")
    if not tui.confirm("Trust the session folder", message, "Open Claude Code"):
        raise CharmerError("launch cancelled", "run charmer when you are ready to trust the session folder")
    path = util.state_dir() / "trust-settings.json"
    env = _environment(catalog.load(), catalog.config()["settings"])
    switches = UPDATES_OFF | scope.client_env()
    util.write_json(path, {"apiKeyHelper": shlex.quote(util.launcher()) + " token", "disableClaudeAiConnectors": True,
                           "env": switches, "permissions": {"defaultMode": "default"}})
    subprocess.run([str(claude.path()), "--settings", str(path)], cwd=util.private_dir(path.parent / "scopes"),
                   env=env | switches)
    if trust_needed():
        raise CharmerError("the session folder is not trusted", message)


def perform(plan):
    from charmer import claude, sessions

    claude.verify()
    connected = creds.connected(plan.cat)
    for binding in (plan.lineup.lead, *plan.lineup.agents.values()):
        if binding.provider not in connected:
            raise profiles.disconnected(plan.cat, binding.provider)
    gateway.ensure(interactive=plan.interactive)
    gateway.apply()
    if plan.interactive and trust_needed():
        trust_step()
    if not plan.cwd.is_dir():
        raise CharmerError(f"session folder not found: {clean(plan.cwd)}", "restore the project folder and try again")
    for path in (plan.cwd / ".claude/agents").glob("*.md"):
        header = re.match(r"---\s*\n(.*?)\n---", path.read_text(errors="replace"), re.S)
        name = header and re.search(r'''^\s*name:\s*['"]?(cm-[\w-]+)['"]?\s*(?:#.*)?$''', header[1], re.M)
        if name and name[1] in plan.lineup.agents:
            raise CharmerError(f"{clean(path)} already defines {name[1]}", "rename the project agent, then try again")
    record = plan.record
    with catalog.lock(), sessions.lock(record["id"]):
        if plan.action != "fork" and sessions.running(record):
            raise CharmerError("this session is running", "exit it before resuming, or use --fork")
        if record["profile"]:
            profiles.get(record["profile"])  # It can have been renamed or removed since the plan was made.
        scope.write(record, plan.lineup, plan.cat, connected)
        record["last_used"] = util.now()
        sessions.save(record)
        try:
            os.chdir(plan.cwd)
            return os.execve(plan.argv[0], plan.argv, plan.env)
        except OSError as exc:
            error = CharmerError(f"could not launch in {clean(plan.cwd)}: {clean(exc)}", "check the folder and run charmer doctor")
    if plan.action != "resume":
        sessions.forget(record)  # Takes the record lock itself.
    raise error
