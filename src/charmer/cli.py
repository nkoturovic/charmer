"""Command line and line-mode launcher."""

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
                text, status = sessions.hook(event, sid, int(epoch), sys.stdin.read())
                if status:
                    raise ValueError
                sys.stdout.write(text)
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


def _parse(argv):
    import argparse

    class Parser(argparse.ArgumentParser):
        def error(self, message):
            # Never repeat a key accidentally supplied on the command line.
            super().error("use set-key ID [--from-file FILE]" if "set-key" in argv else clean(message))

    root = Parser(prog="charmer", allow_abbrev=False)
    root.set_defaults(verb=None, json=False, yes=False, no_subagents=False, model=None)
    root.add_argument("--profile")
    resume = root.add_mutually_exclusive_group()
    resume.add_argument("-r", nargs="?", const="", metavar="SESSION")
    resume.add_argument("-c", action="store_true")
    for flag in ("--fork", "--line", "--no-color", "--print-launch", "--version"):
        root.add_argument(flag, action="store_true")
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
        "gateway": ("status --json", "start", "stop --yes", "restart --new-token --yes", "logs -n", "run"),
        None: ("direct model? --no-subagents --print-launch", "claude --from --yes", "doctor --json",
               "update --check --rollback --from-dir --yes", "uninstall --keep-credentials --yes"),
    }
    options = {
        "pool": dict(choices=("claude", "chatgpt")), "via": dict(choices=("account", "key")),
        "--kind": dict(required=True, choices=("anthropic", "openai")), "--url": dict(required=True),
        "--key-name": {}, "--name": {}, "--family": {}, "--default-effort": {}, "--as": dict(dest="key"),
        "--context": dict(type=int), "--efforts": dict(type=lambda s: s.split(",")), "-n": dict(type=int, default=50),
        "--older-than": dict(type=lambda s: int(s.removesuffix("d"))), "--from": dict(type=Path, dest="source"),
        "--from-file": dict(type=Path), "--from-dir": dict(type=Path),
        "--print-launch": dict(action="store_true", default=argparse.SUPPRESS),
    }
    commands = root.add_subparsers(dest="command")
    for group, verbs in forms.items():
        parent = commands.add_parser(group).add_subparsers(dest="verb", required=True) if group else commands
        for form in verbs:
            verb, *fields = form.split()
            parser = parent.add_parser(verb, allow_abbrev=False)
            for field in fields:
                if field in options:
                    parser.add_argument(field, **options[field])
                elif field.startswith("-"):
                    parser.add_argument(field, action="store_true")
                else:
                    parser.add_argument(field.rstrip("?*+"), nargs=field[-1] if field[-1] in "?*+" else None)
    end = argv.index("--") if "--" in argv else len(argv)
    a = root.parse_args(argv[:end])
    if a.version or a.command and (a.r is not None or a.c or a.fork or a.profile):
        root.error("choose a single command")
    if a.command not in (None, "direct") and (a.print_launch or end < len(argv)):
        root.error("Claude Code arguments need a launch")
    if a.fork and a.r is None and not a.c:
        root.error("--fork needs -r or -c")
    if a.verb == "forget":
        if bool(a.sessions) == a.ended or a.older_than is not None and (not a.ended or a.older_than < 0):
            root.error("choose sessions or --ended [--older-than DAYS]")
    if a.command == "update" and a.rollback and (a.check or a.from_dir):
        root.error("--rollback cannot be combined with --check or --from-dir")
    return a, argv[end + 1:]


def _note(text):
    print(clean(text, newlines=True), file=sys.stderr)


def _read(prompt):
    print(clean(prompt), end=" ", file=sys.stderr, flush=True)
    return input().strip()


def _ask(question, default=False):
    if not sys.stdin.isatty():
        return False
    answer = _read(question + (" [Y/n]" if default else " [y/N]")).lower()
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
    if not name:
        raise CharmerError("no profile is ready", "connect a provider: charmer providers list")
    if card:
        lineup = profiles.evaluate(profiles.get(name), cat, connected, name)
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
    elif a.verb in ("rename", "copy"):
        if a.verb == "rename" and profiles.get(a.src).get("seed"):
            raise CharmerError("built-in profiles cannot be renamed", "use charmer profile copy SRC DST")
        profiles.copy(a.src, a.dst)
        if a.verb == "rename":
            profiles.remove(a.src)
    elif a.verb == "rm":
        _confirm(f"Remove profile {a.name}?", a.yes)
        profiles.remove(a.name)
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


def _key():
    import termios
    attrs = termios.tcgetattr(0)
    hidden = attrs.copy()
    hidden[3] &= ~termios.ECHO
    try:
        termios.tcsetattr(0, termios.TCSAFLUSH, hidden)
        return _read("Key:")
    finally:
        termios.tcsetattr(0, termios.TCSAFLUSH, attrs)
        _note("")


def _catalog(a):
    from charmer import catalog, creds, discover, gateway
    if a.verb in ("sign-in", "sign-out"):
        pool = "codex" if a.pool == "chatgpt" else a.pool
        if a.verb == "sign-out":
            _confirm(f"Sign out of {a.pool}?", a.yes)
            creds.sign_out(pool)
            return
        if not creds.consent_current(pool):
            _note(creds.consent_text(pool)[1])
            _confirm("Do you agree?")
            creds.record_consent(pool)
        if not creds.sign_in(pool, a.no_browser):
            raise CharmerError("sign-in did not finish", f"charmer providers sign-in {a.pool}")
        return
    if a.verb == "refresh":
        discover.refresh(force=True)
        return
    if a.verb == "new":
        for model in discover.news():
            print(clean(f"{model.provider} {model.id} {model.name}"))
        return
    if a.command == "models" and a.verb == "add":
        fields = ("key", "name", "context", "efforts", "default_effort")
        overrides = {k: vars(a)[k] for k in fields if vars(a)[k] is not None}
        print("Added", clean(discover.add(a.provider, a.id, **overrides)))
        return
    cat = catalog.load()
    if a.verb == "list":
        connected = creds.connected(cat)
        if a.command == "models":
            rows = {k: dict(m, ready=catalog.ready(cat, k, connected)) for k, m in cat.models.items()}
            lines = (f"{k} {m['name']} {m['context']} {','.join(m['efforts'])} {'ready' if m['ready'] else ''}"
                     for k, m in rows.items())
        else:
            rows = {k: dict(name=p["name"], connection=connected.get(k)) for k, p in cat.providers.items()}
            lines = (f"{k} {p['name']} {p['connection'] or 'not connected'}" for k, p in rows.items())
        return _report(a, a.command, rows, lines)
    provider = cat.providers.get(a.id)
    if a.verb in ("set-key", "rm-key"):
        if not provider or not provider.get("key_name"):
            raise CharmerError("no key name for this provider", "charmer providers list")
        if a.verb == "set-key":
            creds.set_key(provider["key_name"], a.from_file.read_text().strip() if a.from_file else _key())
        else:
            _confirm(f"Remove the key for {a.id}?", a.yes)
            creds.delete_key(provider["key_name"])
        return
    if a.verb == "test":
        if a.id not in creds.connected(cat):
            raise CharmerError("this provider is not connected", "charmer providers list")
        try:
            listed = discover.listing(a.id, cat)
        except (ValueError, TypeError, KeyError):
            raise CharmerError("could not read the model list", "check the provider address") from None
        print(f"{clean(provider['name'])}: connected, {len(listed)} models listed")
        return
    if a.verb == "rm":
        _confirm(f"Remove {a.id}?", a.yes)
    with catalog.edit_config() as config:
        entries = config[a.command]
        if a.verb == "rm":
            if a.id not in entries or a.command == "providers" and "kind" not in entries[a.id]:
                raise CharmerError("only your own entries can be removed", f"charmer {a.command} list")
            if a.command == "providers" and any(m["provider"] == a.id for m in cat.models.values()):
                raise CharmerError("this provider still has models", "remove them first: charmer models rm KEY")
            del entries[a.id]
        elif a.verb == "use":
            if not provider or "key" not in provider:
                raise CharmerError("this provider has no account option", "charmer providers list")
            entries.setdefault(a.id, {})["via"] = a.via
        else:
            if provider:
                raise CharmerError("provider already exists", "choose another id")
            doc = dict(name=a.name or a.id, kind=a.kind, base_url=a.url)
            doc.update({k: vars(a)[k] for k in ("key_name", "family") if vars(a)[k]})
            catalog.check_provider(dict(doc, id=a.id))
            entries[a.id] = doc
    gateway.apply()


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
        gateway.ensure(interactive=interactive)
    else:
        from charmer import sessions
        active = [r["title"] or r["id"] for r in sessions.every() if sessions.running(r)]
        if active:
            _confirm(f"Interrupt {', '.join(active)} and {a.verb} the gateway?", a.yes)
        if a.verb == "stop":
            gateway.stop()
        else:
            gateway.restart(new_token=a.new_token)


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
        mode = "sessions" if a.r == "" else a.command or "card"
        if not a.line and os.getenv("CHARMER_LINE") != "1":
            if os.getenv("TERM") in (None, "", "dumb"):
                _note("Using line mode. For the full screen, try TERM=xterm-256color.")
            else:
                try:
                    from charmer import screens, tui
                except ImportError:
                    pass
                else:
                    return tui.run(getattr(screens, mode), line=a.line, no_color=a.no_color)
        if mode == "sessions":
            rows = sessions.every()
            for i, r in enumerate(rows, 1):
                _note(f"{i}. {r['title'] or r['id']} {r['cwd']}")
            number = int(_read("Session number:"))
            if not 1 <= number <= len(rows):
                raise CharmerError("no such session", "charmer sessions list")
            record = rows[number - 1]
        elif mode == "direct":
            a.model = _read("Model[:effort]:")
        else:
            a.profile = _default(card=True)
            _confirm(f"Launch {a.profile}?", default=True)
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
        return a.yes or _ask(question, default=True)

    def progress(received, total):
        print(f"\r{received:,} / {total:,} bytes", end="\n" if received == total else "", file=sys.stderr, flush=True)

    _note(f"charmer {a.command} … Ctrl-C cancels")
    if a.command == "claude":
        from charmer import claude
        print(clean(claude.ensure(a.source, confirm, progress=progress)))
        return
    from charmer import update
    if a.command == "uninstall":
        return update.uninstall(a.keep_credentials, _ask, yes=a.yes)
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
    if interactive and not a.json and not a.print_launch and a.verb != "refresh":
        discover.refresh_in_background()
    if a.verb in ("test", "refresh", "start", "restart", "sign-in"):
        _note(f"{a.command} {a.verb} … Ctrl-C cancels")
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
