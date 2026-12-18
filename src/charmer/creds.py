"""Provider keys and account sign-ins. Only the gateway reads account tokens."""

import hashlib
import os
import re
import signal
import stat
import subprocess
from pathlib import Path

from charmer import util
from charmer.util import CharmerError

_POOLS = {"claude-account": "claude", "chatgpt-account": "codex"}
_NAME = r"[A-Z0-9_]+"
_VALUE = r"[A-Za-z0-9._~+/=@:-]+"
_ASSIGNMENT = re.compile(rf"""(?:export[ \t]+)?({_NAME})[ \t]*=[ \t]*(['"]?)({_VALUE})\2[ \t]*""")


def require_human():
    fix = "run this command in a separate terminal outside Claude Code"
    if "CHARMER_MANAGED_ID" in os.environ or "CLAUDECODE" in os.environ:
        raise CharmerError("this action is not available inside a Claude Code session", fix)
    if not os.isatty(0) or not os.isatty(1):
        raise CharmerError("this action needs terminal input and output", fix)


def key_path():
    from charmer import catalog

    path = catalog.config()["settings"]["key_file"]
    return Path(path).expanduser() if path else util.config_dir() / "secrets/provider-keys.env"


def _lines(path):
    try:
        return path.read_bytes().decode().splitlines(keepends=True)
    except FileNotFoundError:
        return []
    except UnicodeDecodeError:
        raise CharmerError("the key file is not valid UTF-8", "save the file as UTF-8") from None


def _parse(lines):
    entries = {}
    for i, line in enumerate(lines):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = _ASSIGNMENT.fullmatch(line.rstrip("\r\n"))
        if not match:
            raise CharmerError(f"invalid key file entry on line {i + 1}", "use NAME=value, one key per line")
        name, _, value = match.groups()
        if name in entries:
            raise CharmerError(f"duplicate key on line {i + 1}", "keep just one entry for each name")
        entries[name] = i, value
    return entries


def keys():
    entries = _parse(_lines(key_path()))
    return {name: value for name, (_, value) in entries.items()}


def _edit_key(name, value):
    from charmer import gateway

    if not re.fullmatch(_NAME, name):
        raise CharmerError("invalid key name", "use only A-Z, 0-9 and _")
    path = key_path()
    with util.lock(f"{path}.lock"):
        lines = _lines(path)
        entries = _parse(lines)
        if name in entries:
            i, _ = entries[name]
            prefix = lines[i].split(name, 1)[0]
            lines[i] = f"{prefix}{name}={value}\n" if value is not None else ""
        elif value is not None:
            if lines and not lines[-1].endswith("\n"):
                lines[-1] += "\n"
            lines.append(f"{name}={value}\n")
        else:
            return
        _parse(lines)
        util.write_private(path, "".join(lines))
    gateway.apply()


def set_key(name, value):
    require_human()
    if not re.fullmatch(_VALUE, value):
        raise CharmerError("invalid key value", "use only letters, digits and . _ ~ + / = @ : -")
    _edit_key(name, value)


def delete_key(name):
    _edit_key(name, None)


def consent_text(pool):
    texts = util.read_json(Path(__file__).with_name("data") / "texts.json")["consent"]
    entry = texts["chatgpt" if pool == "codex" else pool]
    return entry["id"], entry["text"]


def _consent(pool):
    text_id, text = consent_text(pool)
    return {"id": text_id, "sha256": hashlib.sha256(text.encode()).hexdigest()}


def consent_current(pool):
    from charmer import catalog

    saved = catalog.config()["consents"].get(pool, {})
    return all(saved.get(key) == value for key, value in _consent(pool).items())


def record_consent(pool):
    from charmer import catalog

    require_human()
    with catalog.edit_config() as config:
        config["consents"][pool] = {**_consent(pool), "at": util.now()}


def _records(pool):
    records = {}
    for path in (util.data_dir() / "auth").glob("*.json"):
        prefixes = (p for p in _POOLS.values() if path.name.startswith(p + "-"))
        if max(prefixes, key=len, default=None) != pool:
            continue
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISREG(info.st_mode):
            records[path.name] = info.st_size, info.st_mtime_ns
    return records


def accounts(pool):
    return sorted(_records(pool))


def sign_in(pool, no_browser=False):
    from charmer import gateway

    if not consent_current(pool):
        raise CharmerError("personal use has not been confirmed", "review the terms in Providers and models")
    require_human()
    cwd = util.private_dir(gateway.workdir())
    if (cwd / ".env").exists():
        raise CharmerError("the gateway would load a .env file", f"move .env out of {util.clean(cwd)}")
    util.private_dir(util.data_dir() / "auth")
    gateway.apply()
    before = _records(pool)
    argv = gateway.login_argv(pool, no_browser)
    code = subprocess.run(argv, cwd=cwd, env=gateway.child_env()).returncode
    if code == 13:
        raise CharmerError("the sign-in port is busy", "finish any other sign-in and try again")
    if code in (130, -signal.SIGINT):
        raise KeyboardInterrupt
    # The gateway also exits zero when sign-in fails.
    changed = any(before.get(name) != facts for name, facts in _records(pool).items())
    gateway.apply()
    return changed


def sign_out(pool):
    from charmer import gateway

    names = accounts(pool)
    if not names:
        return 0
    auth = util.data_dir() / "auth"
    day = util.now()[:10].replace("-", "")
    base = auth.with_name(f"auth.signed-out.{pool}.{day}")
    backup, n = base, 1
    while os.path.lexists(backup):
        n += 1
        backup = base.with_name(f"{base.name}.{n}")
    backup.mkdir(mode=0o700)
    for name in names:
        (auth / name).rename(backup / name)
    try:
        gateway.apply()
    finally:
        # A refresh can put a record back during reload. Keep both copies.
        for name in accounts(pool):
            if name in names:
                (auth / name).rename(backup / f"{name}.again")
    return len(names)


def connected(cat):
    stored = keys()
    result = {}
    for provider_id, provider in cat.providers.items():
        if provider.get("disabled"):
            continue
        pool = _POOLS.get(provider["kind"])
        if pool and provider.get("via", "account") == "account":
            if accounts(pool):
                result[provider_id] = "account"
            continue
        name = provider.get("key_name") or provider.get("key", {}).get("name")
        if name in stored:
            result[provider_id] = "key"
        elif not name and provider["kind"] == "openai":
            result[provider_id] = "keyless"
    return result
