"""Read-only checks. Never include credentials or settings values in a finding."""

import json
import os
import platform
import re
import shutil
import sys
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path

from charmer import catalog, creds, gateway, util
from charmer.util import CharmerError

POLICY = Path("/Library/Application Support/ClaudeCode" if sys.platform == "darwin" else "/etc/claude-code")


@dataclass
class Check:
    id: str
    level: str
    area: str
    text: str
    fix: str | None = None


def status(checks):
    levels = {check.level for check in checks}
    return "blocked" if "block" in levels else "attention" if "attention" in levels else "ready"


def as_json(checks):
    return json.dumps(dict(version=1, status=status(checks), checks=[asdict(c) for c in checks]))


def as_text(checks):
    marks = {"ok": "✓", "attention": "!", "block": "✗", "info": "·"}
    lines = [f"charmer doctor · {status(checks).title()}", ""]
    area = None
    for c in checks:
        if c.area != area:
            area = c.area
            lines.append(area)
        lines.append(f"  {marks[c.level]} {c.text}")
        if c.fix:
            lines.append(f"    fix: {c.fix}")
    counts = Counter(c.level for c in checks)
    passed, attention = counts["ok"], counts["attention"]
    summary = f"{passed} {'check' if passed == 1 else 'checks'} passed"
    summary += f", {attention} {'needs' if attention == 1 else 'need'} attention"
    if counts["block"]:
        summary += f", {counts['block']} blocked"
    return "\n".join([*lines, summary + "."])


def _gateway(cat, connected, add):
    from charmer import update

    config = catalog.config()
    port = config["settings"]["port"]
    restart = gateway.RESTART + " (between turns)"
    if (util.home() / ".config/systemd/user/default.target.wants/charmer-gateway.service").exists():
        add("unit", "attention", "charmer 2 service enabled.", "systemctl --user disable charmer-gateway.service")
    running = gateway.find()
    if not running:
        if gateway._listening(port):
            return add("port", "block", f"Another program uses port {port}.", "change the port in Settings")
        add("stopped", "info", f"Stopped. The gateway starts on demand on port {port}.")
        if not gateway.token_path().exists():
            return
    elif running.kind == "charmer2":
        return add("old-gateway", "attention", "The charmer 2 gateway is running.", restart)
    elif running.exe != gateway.binary():
        version = update.installed().version
        add("installed", "attention", f"The running gateway differs from the one in charmer {version}.", restart)
    try:
        token = gateway._read_token()
    except CharmerError:
        return add("token", "block", "Gateway token missing or invalid.", gateway.RESTART + " --new-token")
    try:
        served = gateway.served() if running else set()
    except CharmerError:
        return add("auth", "block", "The gateway rejected its token (401).", restart)
    disk = util.read_json(gateway.config_path(), {})
    settings = dict(config["settings"], token=token, server_id=config.get("server_id"),
                    catalog=disk.get("models", {}).get("catalog", ""))
    fresh, sentinel = gateway.render(cat, creds.keys(), connected, settings)
    if (disk and disk != fresh) or (running and (not disk or sentinel not in served)):
        add("configuration", "attention", "The gateway configuration is out of date.", restart)
    if not running:
        return
    if not served:
        return add("running", "block", f"The gateway is not answering on port {port}.", restart)
    add("running", "ok", f"Gateway answering on port {port}.")
    keys = [k for k, m in cat.models.items() if m["provider"] in connected]
    if missing := {catalog.alias(s) for s in catalog.all_selectors(cat, keys)} - served:
        add("served", "attention", "The gateway does not offer: " + ", ".join(sorted(missing)), restart)


def _conflict(doc, keys):
    return doc.get("disableAllHooks") or "apiKeyHelper" in doc or keys.intersection(doc.get("env", {}))


def run():
    from charmer import claude, discover, launch, profiles, sessions

    checks = []

    def add(id, level, text, fix=None):
        checks.append(Check(id, level, area, util.clean(text), util.clean(fix) if fix else None))

    area = "Installation"
    if platform.system() not in ("Linux", "Darwin") or platform.release().endswith("-Microsoft"):
        add("computer", "block", "Unsupported computer.", "use Linux, WSL 2 or macOS")
    if shutil.disk_usage(util.home()).free < 600_000_000:
        add("space", "block", "Not enough disk space.", "free at least 600 MB")
    for name, path in (("launcher", util.launcher()), ("binary", gateway.binary())):
        if not os.access(path, os.X_OK):
            add(name, "block", f"Cannot run {path}.", "reinstall charmer")
    try:
        claude.verify(full=True)
        add("claude", "ok", "Claude Code copy verified.")
    except (OSError, CharmerError):
        add("claude", "block", "Claude Code is missing or did not verify.", "charmer claude")
    try:
        area = "Files"
        folders = [util.config_dir(), util.state_dir(), util.data_dir()]
        for path in (*folders, creds.key_path(), gateway.token_path(), gateway.config_path()):
            if not path.exists() and not path.is_symlink():
                continue
            info = path.lstat()
            valid = path.is_dir() if path in folders else path.is_file()
            if not valid or path.is_symlink() or info.st_uid != os.getuid() or info.st_mode & 0o077:
                add("private", "block", "Unsafe folder or file.", f"make {path} private, owned by you and not a link")
                return checks
        cat = catalog.load()
        connected = creds.connected(cat)
        add("files", "ok", "Configuration and provider keys are readable.")
        area = "Gateway"
        _gateway(cat, connected, add)
        area = "Providers"
        if connected:
            names = ", ".join(f"{p} ({mode})" for p, mode in connected.items())
            add("providers", "ok", f"{len(connected)} connected: {names}")
        else:
            add("providers", "block", "No provider connected.",
                "charmer providers sign-in claude|chatgpt or charmer providers set-key <id>")
        errors = util.read_json(util.state_dir() / "refresh.json", {}).get("errors", {})
        for name, mode in connected.items():
            provider = cat.providers[name]
            if mode == "account" and not creds.consent_current(creds._POOLS[provider["kind"]]):
                add("consent", "info", f"{name} will ask for confirmation at the next sign-in.")
            if name in errors:
                code = errors[name]
                detail = f"read (HTTP {code})" if code.isdigit() else "reached"
                fix = "charmer models refresh"
                if code in ("401", "403"):
                    if mode == "key":
                        fix = f"charmer providers set-key {name}"
                    elif mode == "account":
                        fix = "charmer providers sign-in " + provider["kind"].removesuffix("-account")
                add("listing", "attention", f"{provider['name']}: could not be {detail}", fix)
        if connected:
            if not any(m["lead"] and m["provider"] in connected for m in cat.models.values()):
                add("lead", "block", "No connected lead model.", "connect a lead model in Providers and models")
            area = "Profiles"
            try:
                name = catalog.config()["settings"]["default_profile"] or profiles.default_name(cat, connected)
                valid = name and profiles.evaluate(profiles.get(name), cat, connected)
            except CharmerError:
                valid = False
            if not valid:
                add("profile", "block", "No usable default profile.", "charmer profile default NAME")
        area = "Sessions"
        known = {catalog.alias(s) for s in catalog.all_selectors(cat, cat.models)}
        keys = cat.models.keys() | cat.aliases.keys()
        for rec in sessions.every():
            doc = rec["lineup"] or cat.profiles.get(rec["profile"], {})
            lead = doc.get("lead", [])
            refs = [lead] if isinstance(lead, str) else lead
            found = any(ref.partition(":")[0] in keys for ref in refs)
            if rec["lead"]:
                found = catalog.alias(rec["lead"]) in known
            if not found:
                add("session", "attention", f"Session {rec['title'] or rec['id'][:8]} lost its lead model.",
                    f"charmer -r {rec['id']} --profile NAME")
        area = "Claude Code"
        if launch.trust_needed():
            add("trust", "info", "Claude Code will ask you to trust the session folder.",
                "at launch, choose 'Yes, I trust this folder', then type /exit")
        keys = {"ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL"}
        keys.update(p.get("key_name") for p in cat.providers.values())
        user = util.read_json(util.home() / ".claude/settings.json", {})
        if _conflict(user, keys):
            add("settings", "attention", "Claude settings can override gateway access or hooks.",
                "remove credentials, base URL, apiKeyHelper or disableAllHooks from ~/.claude/settings.json")
        if str(user.get("model", "")).startswith("charmer-"):
            add("saved-model", "attention", "A charmer model is saved for plain Claude Code.",
                'remove the "model" line from ~/.claude/settings.json; press s in /model next time')
        for path in [POLICY / "managed-settings.json", *(POLICY / "managed-settings.d").glob("*.json")]:
            doc = util.read_json(path, {})
            if (_conflict(doc, keys | {"ANTHROPIC_MODEL"}) or doc.get("allowManagedHooksOnly")
                    or doc.keys() & {"model", "availableModels", "forceLoginOrgUUID", "allowedProviders"}):
                add("policy", "block", "Managed policy overrides charmer.", "ask your administrator about Claude Code policy")
        for path in Path.cwd().glob(".claude/agents/*.md"):
            if re.search(r'''(?m)^name:\s*['"]?cm-''', path.read_text().split("\n---")[0]):
                add("agent", "block", "A project agent uses a charmer name.", f"rename the agent in {path}")
        proxy = any(v for k, v in os.environ.items() if k.lower() in ("http_proxy", "https_proxy", "all_proxy"))
        bypass = os.getenv("no_proxy") or os.getenv("NO_PROXY", "")
        if proxy and bypass != "*" and not {"127.0.0.1", "localhost", "::1"} <= set(bypass.replace(" ", "").split(",")):
            add("proxy", "attention", "A proxy may receive local requests.", "add 127.0.0.1,localhost,::1 to NO_PROXY")
        area = "Updates"
        if problem := discover.check_stored():
            add("catalog", "attention", problem,
                "charmer models refresh; if this stays, remove ~/.local/state/charmer/catalog.json")
        if version := discover.release_available():
            add("release", "info", f"charmer {version} is available.", "charmer update")
        if news := discover.news():
            count = f"{len(news)} new model" + ("s" if len(news) > 1 else "")
            add("models", "info", f"{count} available.", "charmer models new")
    except (OSError, CharmerError, ValueError):
        add("unreadable", "block", f"Could not finish checking {area}.", "check the file permissions and format")
    return checks
