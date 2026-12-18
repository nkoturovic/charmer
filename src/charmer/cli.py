"""Command line."""

import json
import os
import sys
from pathlib import Path

from charmer import __version__
from charmer.util import CharmerError, clean


def _deny(reason):
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreModelSwitch", "permissionDecision": "deny",
                                             "permissionDecisionReason": reason}}))


def _fast(argv):
    while argv and argv[0] in ("--line", "--no-color"):
        argv = argv[1:]
    match argv:
        case ["--version"]:
            print("charmer", __version__)
        case ["hook", *args]:
            try:
                event, id_flag, sid, epoch_flag, epoch = args
                if event not in ("start", "premodel", "postmodel") or (id_flag, epoch_flag) != ("--id", "--epoch"):
                    raise ValueError
                from charmer import sessions
                sys.stdout.write(sessions.hook(event, sid, int(epoch), sys.stdin.read()))
            except Exception:  # A broken hook must never block the client or silently allow a switch.
                if args[:1] == ["premodel"]:
                    _deny("charmer could not check this model switch; switch refused (fail closed). Run charmer doctor.")
        case ["session-event", *args]:
            sid = args[args.index("--managed-id") + 1] if "--managed-id" in args[:-1] else "<id>"
            reason = f"this session was started by charmer 2; exit and resume it: charmer -r {clean(sid)}"
            if args[:1] == ["premodel"]:
                _deny(reason)
            elif args[:1] == ["start"]:
                print(json.dumps({"systemMessage": reason}))
        case ["lineup", *args]:
            from charmer import lineup
            print(lineup.run(" ".join(args), os.environ.get("CHARMER_MANAGED_ID")))
        case ["token"]:
            from charmer import gateway
            print(gateway.token())
        case ["gateway", "ensure", *args]:
            from charmer import gateway
            from urllib.parse import urlsplit
            running = gateway.find()
            port = 8317 if running and running.kind == "charmer2" else gateway._port()
            if "--base-url" in args[:-1]:
                port = urlsplit(args[args.index("--base-url") + 1]).port or port
            if not running or gateway._get(port, "/healthz")[0] != 200:
                from charmer import importer
                if importer.needed():
                    importer.run()
                gateway.ensure()
        case ["self-install", directory]:
            from charmer import update
            update.self_install(directory)
        case ["refresh", "--background"]:
            from charmer import discover
            discover.refresh()
        case _:
            return False
    return True


HELP = {
    "profile": "Choose the lead and agents for a session",
    "profile list": "List profiles", "profile show": "Show a profile or the default",
    "profile set": "Change models and settings in a profile", "profile copy": "Make a copy under a new name",
    "profile rename": "Rename your profile", "profile rm": "Remove your profile",
    "profile default": "Show or set the default profile",
    "sessions": "Find and manage saved sessions",
    "sessions list": "List sessions and their folders", "sessions show": "Show details of a session",
    "sessions rename": "Change a session title", "sessions forget": "Forget sessions without deleting conversations",
    "providers": "Connect accounts, API keys and your own servers",
    "providers list": "Show providers and how they connect", "providers add": "Add your own provider",
    "providers rm": "Remove a provider you added", "providers set-key": "Save or replace an API key",
    "providers rm-key": "Remove a saved API key", "providers sign-in": "Sign in with a personal account",
    "providers sign-out": "Sign out of an account", "providers use": "Choose an account or API key",
    "providers test": "Check whether the provider lists its models",
    "models": "Find and manage models",
    "models list": "List models, efforts and availability", "models new": "Show newly detected models",
    "models add": "Add a model by its provider ID", "models rm": "Remove a model you added",
    "models refresh": "Check connected providers for new models",
    "gateway": "Manage the local gateway",
    "gateway status": "Check the gateway", "gateway start": "Start the gateway if needed",
    "gateway stop": "Stop the gateway", "gateway restart": "Stop and start the gateway",
    "gateway logs": "Show recent gateway messages", "gateway run": "Run the gateway in the foreground",
    "direct": "Launch with one model instead of a profile", "claude": "Get or check charmer's copy of Claude Code",
    "doctor": "Check your setup and show how to fix problems", "update": "Check for or install a charmer update",
    "uninstall": "Remove charmer and its saved sessions",
    "--profile": "Use this profile for a new or resumed session", "-r": "Resume a session or choose one from a list",
    "-c": "Resume the latest session in this folder", "--fork": "Resume a copy, leaving the original unchanged",
    "--line": "Use text prompts instead of the full screen", "--no-color": "Turn off colors",
    "--print-launch": "Show what would run without starting it", "--version": "Show the charmer version",
    "--json": "Print the result as JSON", "--here": "Only show sessions in this folder",
    "--ended": "Forget all sessions that have ended", "--older-than": "Only those last used more than this many days ago",
    "--kind": "API the server supports", "--url": "Base URL of the provider's API", "--name": "Name to display",
    "--key-name": "Name for the API key, not the key itself", "--family": "Model family for choosing reviewers",
    "--from-file": "Read the API key from a file", "--no-browser": "Show the sign-in link without opening a browser",
    "--as": "Short name to use in profiles", "--context": "Context size in tokens",
    "--efforts": "Comma-separated effort levels", "--default-effort": "Effort to use when none is specified",
    "--new-token": "Replace the gateway token", "-n": "Number of lines to show (default: 50)",
    "--no-subagents": "Run without any agents under the lead", "--from": "Use a local Claude Code file",
    "--check": "Check without installing", "--rollback": "Go back to the previous version",
    "--from-dir": "Use release files from this folder", "--keep-credentials": "Keep keys and sign-ins without asking",
    "--yes": "Confirm the action without asking", "uninstall --yes": "Confirm removal of charmer, not keys or sign-ins",
    "gateway start --yes": "Allow taking over from the charmer 2 gateway without asking",
    "gateway stop --yes": "Allow interrupting sessions and stopping the charmer 2 gateway",
    "gateway restart --yes": "Allow interrupting sessions and taking over from charmer 2",
    "name": "Profile name", "src": "Current profile name", "dst": "New profile name",
    "assignments": "One or more SLOT=VALUE changes", "model": "MODEL[:EFFORT], or choose from a list",
    "session": "Session ID or title", "sessions forget sessions": "Session IDs or titles", "title": "New title",
    "id": "Provider ID", "provider": "Provider ID", "models add id": "Model ID used by the provider",
    "models rm id": "Model's short name", "pool": "Account to use", "via": "How to connect",
}


def _parse(argv):
    import argparse

    class Parser(argparse.ArgumentParser):
        def error(self, message):
            # Never repeat a key accidentally supplied on the command line.
            super().error("use set-key ID [--from-file FILE]" if "set-key" in argv else clean(message))

    passthrough = "Use -- CLAUDE_ARGS… to pass arguments to Claude Code when launching a session."
    root = Parser(prog="charmer", allow_abbrev=False, epilog=passthrough,
                  description="Launch Claude Code with your choice of models. Run charmer alone to choose a profile.")
    root.set_defaults(verb=None, json=False, yes=False, no_subagents=False, model=None, error=root.error)
    root.add_argument("--profile", metavar="NAME", help=HELP["--profile"])
    resume = root.add_mutually_exclusive_group()
    resume.add_argument("-r", nargs="?", const="", metavar="SESSION", help=HELP["-r"])
    resume.add_argument("-c", action="store_true", help=HELP["-c"])
    for flag in ("--fork", "--line", "--no-color", "--print-launch", "--version"):
        root.add_argument(flag, action="store_true", help=HELP[flag])
    forms = {
        "profile": ("list --json", "show name? --json", "set name assignments+", "copy src dst", "rename src dst",
                    "rm name --yes", "default name?"),
        "sessions": ("list --here --json", "show session --json", "rename session title",
                     "forget sessions* --ended --older-than --yes"),
        "providers": ("list --json", "add id --kind --url --name --key-name --family", "rm id --yes",
                      "set-key id --from-file", "rm-key id --yes", "sign-in pool --no-browser", "sign-out pool --yes",
                      "use id via", "test id"),
        "models": ("list --json", "new", "add provider id --as --name --context --efforts --default-effort",
                   "rm id --yes", "refresh"),
        "gateway": ("status --json", "start --yes", "stop --yes", "restart --new-token --yes", "logs -n", "run"),
        None: ("direct model? --no-subagents --print-launch", "claude --from --yes", "doctor --json",
               "update --check --rollback --from-dir --yes", "uninstall --keep-credentials --yes"),
    }
    options = {
        "pool": dict(choices=("claude", "chatgpt")), "via": dict(choices=("account", "key")),
        "--kind": dict(required=True, choices=("anthropic", "openai")), "--url": dict(required=True),
        "--key-name": {}, "--name": {}, "--family": {}, "--default-effort": {}, "--as": dict(dest="key"),
        "--context": dict(type=int), "--efforts": dict(type=lambda s: s.split(",")), "-n": dict(type=int, default=50),
        "--older-than": dict(type=lambda s: int(s.removesuffix("d")), metavar="DAYS"),
        "--from": dict(type=Path, dest="source", metavar="FILE"), "--from-file": dict(type=Path, metavar="FILE"),
        "--from-dir": dict(type=Path, metavar="DIR"),
        "--print-launch": dict(action="store_true", default=argparse.SUPPRESS),
    }
    commands = root.add_subparsers(dest="command", metavar="COMMAND")
    for group, verbs in forms.items():
        parent = commands
        if group:
            section = commands.add_parser(group, help=HELP[group], description=HELP[group])
            parent = section.add_subparsers(dest="verb", required=True, metavar="ACTION")
        for form in verbs:
            verb, *fields = form.split()
            command = f"{group} {verb}" if group else verb
            parser = parent.add_parser(verb, allow_abbrev=False, help=HELP[command], description=HELP[command])
            parser.set_defaults(error=parser.error)
            if verb == "direct":
                parser.epilog = passthrough
            elif verb == "set":
                parser.epilog = (
                    "Use SLOT=MODEL[:EFFORT] or a comma-separated list in order of preference, e.g. lead=opus,astra. "
                    "Slots: lead, explorer, analyst, analyst-strong, designer, implementer, implementer-light, "
                    "implementer-strong, reviewer, reviewer-strong. Agent names may start with cm-. "
                    "Use SLOT= to unbind an agent. Settings: explore, plan, general_purpose, workflows, compact_percent."
                )
            for field in fields:
                name = field.rstrip("?*+")
                help_text = HELP.get(f"{command} {name}") or HELP[name]
                if field in options:
                    parser.add_argument(field, help=help_text, **options[field])
                elif field.startswith("-"):
                    parser.add_argument(field, action="store_true", help=help_text)
                else:
                    parser.add_argument(name, nargs=field[-1] if name != field else None, help=help_text)
    end = argv.index("--") if "--" in argv else len(argv)
    a, unknown = root.parse_known_args(argv[:end])
    if unknown:
        a.error("unrecognized arguments: " + " ".join(unknown))
    if a.version or a.command and (a.r is not None or a.c or a.fork or a.profile):
        root.error("choose a single command")
    if a.command not in (None, "direct") and (a.print_launch or end < len(argv)):
        a.error("Claude Code arguments need a launch")
    if a.fork and a.r is None and not a.c:
        root.error("--fork needs -r or -c")
    if a.verb == "forget":
        if bool(a.sessions) == a.ended or a.older_than is not None and (not a.ended or a.older_than < 0):
            a.error("choose sessions or --ended [--older-than DAYS]")
    if a.command == "update" and a.rollback and (a.check or a.from_dir):
        a.error("--rollback cannot be combined with --check or --from-dir")
    return a, argv[end + 1:]


def _note(text):
    print(clean(text, newlines=True), file=sys.stderr)


def _status(text):
    _note(f"{text}… Ctrl-C cancels")


def _read(prompt):
    print(clean(prompt), end=" ", file=sys.stderr, flush=True)
    return input().strip()


def _ask(question, default=False):
    if not sys.stdin.isatty():
        raise CharmerError("confirmation needs a terminal", "run in a terminal or add --yes")
    try:
        answer = _read(question + (" [Y/n]" if default else " [y/N]")).lower()
    except EOFError:
        _note("")
        return False
    return answer in ("y", "yes") or (default and not answer)


def _confirm(question, yes=False, default=False):
    if not yes and not _ask(question, default):
        raise CharmerError("cancelled")


def _report(a, key, data, lines=None):
    if a.json:
        print(json.dumps({"version": 1, key: data}))
    else:
        print("\n".join(map(clean, lines)) if lines is not None else json.dumps(data, indent=2))


def _default(card=False):
    from charmer import catalog, creds, profiles
    cat = catalog.load()
    connected = creds.connected(cat)
    name = profiles.default_name(cat, connected)
    if name and not card:
        return name
    if not name:
        # Evaluation explains how to connect the preferred lead's provider.
        preferred = catalog.config()["settings"]["default_profile"]
        name = preferred if preferred in cat.profiles else "balanced"
    lineup = profiles.evaluate(profiles.get(name, cat), cat, connected, name)
    if card:
        _note(f"{name} in {Path.cwd()}\nLead: {lineup.lead.name} ({lineup.lead.provider}) · {len(lineup.agents)} agents")
    return name


def _profile(a):
    from charmer import profiles
    if a.verb == "list":
        names = profiles.names()
        _report(a, "profiles", names, names)
    elif a.verb == "show":
        _report(a, "profile", profiles.get(a.name or _default()))
    elif a.verb == "default":
        if a.name:
            profiles.set_default(a.name)
        print(clean(a.name or _default()))
    elif a.verb == "copy":
        profiles.copy(a.src, a.dst)
        print("Copied profile", clean(a.src), "to", clean(a.dst))
    elif a.verb == "rename":
        from charmer import catalog, creds
        if profiles.get(a.src).get("seed"):
            raise CharmerError("built-in profiles cannot be renamed", "use charmer profile copy SRC DST")
        cat = catalog.load()
        default = catalog.config()["settings"]["default_profile"] or profiles.default_name(cat, creds.connected(cat))
        profiles.copy(a.src, a.dst)
        profiles.remove(a.src)
        if a.src == default:
            profiles.set_default(a.dst)
        print("Renamed profile", clean(a.src), "to", clean(a.dst))
    elif a.verb == "rm":
        if profiles.get(a.name).get("seed"):
            raise CharmerError("built-in profiles cannot be removed", "choose your own profile from charmer profile list")
        _confirm(f"Remove profile {a.name}?", a.yes)
        profiles.remove(a.name)
        print("Removed profile", clean(a.name))
    else:
        doc = profiles.get(a.name)
        seed = doc.pop("seed", False)
        for assignment in a.assignments:
            slot, sep, value = assignment.partition("=")
            if not sep or not slot or slot == "lead" and not value:
                raise CharmerError("expected SLOT=MODEL", "charmer profile set --help")
            if slot in ("explore", "plan", "general_purpose", "workflows", "compact_percent"):
                doc[slot] = int(value) if slot == "compact_percent" else value
                continue
            target = doc if slot == "lead" else doc.setdefault("agents", {})
            role = slot if slot == "lead" else "cm-" + slot.removeprefix("cm-")
            if value:
                target[role] = value.split(",") if "," in value else value
            else:
                target.pop(role, None)
        profiles.save(a.name, doc)
        print("Copied and saved" if seed else "Saved", clean(a.name))


def _sessions(a):
    from charmer import sessions
    if a.verb == "rename":
        sessions.rename(sessions.find(a.session), a.title)
        print("Renamed session to", clean(a.title))
    elif a.verb == "show":
        record = sessions.find(a.session)
        _report(a, "session", dict(record, running=sessions.running(record)))
    elif a.verb == "list":
        rows = [dict(r, running=sessions.running(r)) for r in sessions.every() if not a.here or r["cwd"] == os.getcwd()]
        lines = (f"{r['id']} {'running' if r['running'] else 'ended'} {r['title'] or ''} {r['cwd']}" for r in rows)
        _report(a, "sessions", rows, lines)
    else:
        rows = sessions.ended(a.older_than) if a.ended else [sessions.find(s) for s in a.sessions]
        if rows:
            _confirm("Forget " + ", ".join(r["id"] for r in rows) + "?", a.yes)
            for record in rows:
                sessions.forget(record)
        print(f"Forgot {len(rows)} session{'s' if len(rows) != 1 else ''}")


def _key():
    import termios
    attrs = termios.tcgetattr(0)
    hidden = attrs.copy()
    hidden[3] &= ~termios.ECHO
    try:
        termios.tcsetattr(0, termios.TCSAFLUSH, hidden)
        return _read("Key:")
    except EOFError:
        raise CharmerError("cancelled") from None
    finally:
        termios.tcsetattr(0, termios.TCSAFLUSH, attrs)
        _note("")


def _refresh(cat):
    from charmer import creds, discover, profiles
    count = len(creds.connected(cat))
    _status(f"Checking {count} provider{'s' if count != 1 else ''} for new models")
    state = discover.refresh(force=True)
    failed = False
    for provider, code in state["errors"].items():
        if provider in ("catalog", "release"):
            _note(code)
            continue
        failed = True
        issue = "could not be reached" if code == "unreachable" else f"could not be read (HTTP {code})"
        fix = profiles.disconnected(cat, provider).fix if code in ("401", "403") else "charmer models refresh"
        _note(f"{cat.providers[provider]['name']}: {issue} · fix: {fix}")
    count = len(state["new"])
    print(f"{count} new model{'s' if count != 1 else ''}: charmer models new")
    return int(failed)


def _show_moved():
    from contextlib import suppress
    from charmer import discover, util
    moved = discover._state().get("moved")
    if not moved:
        return
    for model, (old, new) in moved.items():
        print(clean(f"{model} is now {new} (was {old})"))
    path = util.state_dir() / "refresh.json"
    with suppress(CharmerError), util.lock(path.with_suffix(".lock"), wait=0):
        saved = discover._state()
        if saved.pop("moved", None) == moved:
            util.write_json(path, saved)


def _add(a, cat):
    from charmer import catalog, discover, gateway
    try:
        if a.command == "models":
            fields = ("key", "name", "context", "efforts", "default_effort")
            overrides = {k: vars(a)[k] for k in fields if vars(a)[k] is not None}
            print("Added model", clean(discover.add(a.provider, a.id, **overrides)))
            return
        if a.id in cat.providers:
            raise CharmerError("provider already exists")
        doc = dict(name=a.name or a.id, kind=a.kind, base_url=a.url)
        doc.update({k: vars(a)[k] for k in ("key_name", "family") if vars(a)[k]})
        catalog.check_provider(dict(doc, id=a.id))
        with catalog.edit_config() as config:
            config["providers"][a.id] = doc
    except CharmerError as exc:
        raise CharmerError(exc.message, "change the value and run the command again") from None
    gateway.apply()
    print("Added provider", clean(a.id))


def _test_provider(cat, pid):
    from charmer import catalog, creds, discover, profiles
    if pid not in cat.providers:
        raise CharmerError("unknown provider", "charmer providers list")
    connection = creds.connected(cat).get(pid)
    if not connection:
        raise profiles.disconnected(cat, pid)
    provider = cat.providers[pid]
    name = clean(provider["name"])
    listing = provider.get("listing")
    if not listing and "kind" in catalog.config()["providers"].get(pid, {}):
        listing = {"auth": "key_name" in provider}  # Own servers default to /models.
    if connection != "keyless" and not (listing and listing["auth"]):
        status = "signed in" if connection == "account" else "key set"
        public = listing or provider["kind"].endswith("-account")
        reason = "its model list does not use the key" if public else "it has no model list"
        print(f"{name}: {status}; not checked ({reason})")
        return
    _status(f"Checking the model list from {name}")
    try:
        count = len(discover.listing(pid, cat))
    except (ValueError, TypeError, KeyError):
        raise CharmerError("could not read the model list", "check the provider address") from None
    if connection == "keyless":
        print(f"{name}: reachable, {count} models listed (no key needed)")
    else:
        print(f"{name}: connected, {count} models listed")


def _catalog(a):
    from charmer import catalog, creds, discover, gateway
    if a.verb in ("sign-in", "sign-out"):
        pool = "codex" if a.pool == "chatgpt" else a.pool
        if a.verb == "sign-out":
            _confirm(f"Sign out of {a.pool}?", a.yes)
            creds.sign_out(pool)
            print("Signed out of", a.pool)
            return
        if not creds.consent_current(pool):
            _note(creds.consent_text(pool)[1])
            _confirm("Do you agree?")
            creds.record_consent(pool)
        _status(f"Signing in to {a.pool}")
        if not creds.sign_in(pool, a.no_browser):
            raise CharmerError("sign-in did not finish", f"charmer providers sign-in {a.pool}")
        print("Signed in to", a.pool)
        return
    if a.verb == "new":
        for model in discover.news():
            print(clean(f"{model.provider} {model.id} {model.name}"))
        return
    cat = catalog.load()
    if a.verb == "refresh":
        return _refresh(cat)
    if a.verb == "add":
        return _add(a, cat)
    if a.verb == "list":
        connected = creds.connected(cat)
        if a.command == "models":
            rows = {k: dict(m, ready=catalog.ready(cat, k, connected)) for k, m in cat.models.items()}
            width = max(len(k) for k in rows)
            lines = [f"{'Model':{width}}  Lead  Name, context, efforts and availability"]
            for k, m in rows.items():
                lead = "yes" if m["lead"] else ""
                lines.append(f"{k:{width}}  {lead:4}  {m['name']} {m['context']} {','.join(m['efforts'])} "
                             f"{'ready' if m['ready'] else ''}")
        else:
            rows = {k: dict(name=p["name"], connection=connected.get(k)) for k, p in cat.providers.items()}
            lines = (f"{k} {p['name']} {p['connection'] or 'not connected'}" for k, p in rows.items())
        _report(a, a.command, rows, lines)
        if a.command == "models" and not a.json:
            _show_moved()
        return
    if a.verb == "test":
        return _test_provider(cat, a.id)
    provider = cat.providers.get(a.id)
    if a.verb in ("set-key", "rm-key"):
        if not provider or not provider.get("key_name"):
            raise CharmerError("no key name for this provider", "charmer providers list")
        if a.verb == "set-key":
            creds.set_key(provider["key_name"], a.from_file.read_text().strip() if a.from_file else _key())
            print("Saved key for", clean(a.id))
        else:
            _confirm(f"Remove the key for {a.id}?", a.yes)
            creds.delete_key(provider["key_name"])
            print("Removed key for", clean(a.id))
        return
    if a.verb == "rm":
        entry = catalog.config()[a.command].get(a.id)
        if entry is None or a.command == "providers" and "kind" not in entry:
            raise CharmerError("only your own entries can be removed", f"charmer {a.command} list")
        if a.command == "providers" and any(m["provider"] == a.id for m in cat.models.values()):
            raise CharmerError("this provider still has models", "remove them first: charmer models rm KEY")
        _confirm(f"Remove {a.id}?", a.yes)
        with catalog.edit_config() as config:
            if config[a.command].get(a.id) != entry:
                raise CharmerError("the entry changed", f"charmer {a.command} list")
            del config[a.command][a.id]
        message = f"Removed {a.command.removesuffix('s')} {a.id}"
    else:
        if not provider or "key" not in provider:
            raise CharmerError("this provider has no account option", "charmer providers list")
        with catalog.edit_config() as config:
            config["providers"].setdefault(a.id, {})["via"] = a.via
        message = f"{a.id} now uses your {a.via}"
    gateway.apply()
    print(clean(message))


def _gateway(a, interactive):
    from charmer import gateway
    if a.verb == "status":
        info = gateway.status()
        _report(a, "gateway", info, (f"{k}: {v}" for k, v in info.items() if v is not None))
    elif a.verb == "logs":
        print(gateway.logs(a.n), end="")
    elif a.verb == "run":
        gateway.run()
    elif a.verb == "start":
        _status("Starting the gateway")
        gateway.ensure(interactive=interactive, yes=a.yes)
        print("Gateway is running")
    else:
        from charmer import sessions
        active = [r["title"] or r["id"] for r in sessions.every() if sessions.running(r)]
        if active:
            _confirm(f"Interrupt {', '.join(active)} and {a.verb} the gateway?", a.yes)
        if a.verb == "stop":
            _status("Stopping the gateway")
            gateway.stop(yes=a.yes)
            print("Gateway stopped")
        else:
            _status("Restarting the gateway")
            gateway.restart(new_token=a.new_token, yes=a.yes)
            print("Gateway restarted")


def _target(a, interactive):
    from charmer import launch, sessions
    cwd = Path.cwd()
    record = None
    if a.c:
        record = sessions.latest_for(cwd)
        if not record:
            raise CharmerError("no session in this folder", "charmer sessions list")
    elif a.r:
        record = sessions.find(a.r)
    elif a.r == "" or not (a.model or a.profile):
        from charmer import screens, tui
        mode = "sessions" if a.r == "" else a.command or "card"
        return tui.run(getattr(screens, mode), line=a.line, no_color=a.no_color)
    if record:
        cwd = Path(record["cwd"])
    lineup = {"lead": a.model, "agents": {}} if a.model else None
    return launch.Target("resume" if record else "new", a.profile, lineup, record, cwd, a.no_subagents, interactive)


def _launch(a, tail, interactive):
    from dataclasses import replace
    from charmer import launch
    target = _target(a, interactive)
    if target is None:
        return
    target = replace(target, action="fork" if a.fork else target.action, profile=a.profile or target.profile,
                     no_subagents=a.no_subagents or target.no_subagents)
    plan = launch.prepare(target, tail)
    if a.print_launch:
        print(clean(launch.describe(plan), newlines=True))
    else:
        launch.perform(plan)


def _maintenance(a):
    def confirm(question):
        if a.command == "uninstall":
            # --yes never answers the separate question about deleting credentials.
            return sys.stdin.isatty() and _ask(question)
        return a.yes or _ask(question, default=True)

    def progress(received, total):
        print(f"\r{received:,} / {total:,} bytes", end="\n" if received == total else "", file=sys.stderr, flush=True)

    if a.command == "claude":
        from charmer import claude
        _status("Checking charmer's copy of Claude Code")
        print(clean(claude.ensure(a.source, confirm, progress=progress)))
        return
    from charmer import update
    if a.command == "uninstall":
        _status("Preparing to remove charmer")
        result = update.uninstall(a.keep_credentials, confirm, yes=a.yes)
        if result is None:
            raise CharmerError("uninstall cancelled", "answer y, or add --yes")
        print(clean(result))
        return
    _status("Restoring the previous version of charmer" if a.rollback else "Checking for charmer updates")
    if a.rollback:
        result = update.rollback(confirm)
    elif not (release := update.check(a.from_dir)):
        result = "charmer is up to date"
    elif a.check:
        result = f"Available: {release.version}"
    else:
        result = update.apply(release, confirm, progress=progress)
    if result is None:
        raise CharmerError("cancelled")
    print(clean(result))


def _dispatch(a, tail):
    interactive = sys.stdin.isatty() and sys.stdout.isatty() and not any(t in ("-p", "--print") for t in tail)
    if a.verb in ("set-key", "rm-key", "sign-in", "sign-out"):
        from charmer import creds
        creds.require_human()
    if a.command in ("claude", "update", "uninstall"):
        return _maintenance(a)
    if not interactive and a.command in (None, "direct") and (a.r == "" or not (a.r or a.c or a.model or a.profile)):
        raise CharmerError("a launch needs a target", "use --profile NAME, direct MODEL or -r SESSION")
    from charmer import discover, importer
    if not a.print_launch and importer.needed():
        importer.run()
    if interactive and not a.json and not a.print_launch and a.verb not in ("refresh", "test"):
        discover.refresh_in_background()
    if a.command == "doctor":
        from charmer import doctor
        checks = doctor.run()
        print(doctor.as_json(checks) if a.json else clean(doctor.as_text(checks), newlines=True))
        return int(doctor.status(checks) == "blocked")
    if a.command == "gateway":
        return _gateway(a, interactive)
    if a.command in (None, "direct"):
        return _launch(a, tail, interactive)
    return {"profile": _profile, "sessions": _sessions, "providers": _catalog, "models": _catalog}[a.command](a)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    a = None
    try:
        if _fast(argv):
            return 0
        a, tail = _parse(argv)
        return _dispatch(a, tail) or 0
    except SystemExit as exc:
        return exc.code
    except KeyboardInterrupt:
        _note("charmer: cancelled")
        return 130
    except (CharmerError, OSError, ValueError, EOFError) as exc:
        message = clean(exc) if isinstance(exc, (CharmerError, OSError)) else "invalid or missing input"
        fix = getattr(exc, "fix", None)
        _note("charmer: " + message)
        if fix:
            _note("  fix: " + clean(fix))
        if a and a.json:
            print(json.dumps({"version": 1, "error": message, "fix": fix}))
        return 1
