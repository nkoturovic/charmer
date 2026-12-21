"""The local gateway: configuration, process and authenticated model list."""

import hashlib
import http.client
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import time
from collections import deque, namedtuple
from pathlib import Path

from charmer import util
from charmer.util import CharmerError

Gateway = namedtuple("Gateway", "pid kind exe")
HOST = "127.0.0.1"
RESTART = "charmer gateway restart"
COMPAT = "openai-compatibility"


def binary():
    if path := os.getenv("CHARMER_GATEWAY_BIN"):
        return Path(path).resolve()
    return Path(__file__).resolve().parents[4] / "libexec/charmer/cli-proxy-api"


def config_path():
    return util.config_dir() / "gateway.json"


def token_path():
    return util.config_dir() / "api-key"


def workdir():
    return util.state_dir() / "gateway"


def _port():
    # The helper must not load the catalog on a running gateway.
    return util.read_json(util.config_dir() / "charmer.json", {}).get("settings", {}).get("port", 18317)


def base_url():
    return f"http://{HOST}:{_port()}"


def _mapping(wire, alias):
    return {"name": wire, "alias": alias, "force-mapping": True}


def _models(cat, provider, route, payload):
    from charmer import catalog

    kind = provider["kind"]
    models = []
    for key, line in sorted(cat.models.items()):
        if line["provider"] != provider["id"]:
            continue
        efforts = line["efforts"] if kind in ("anthropic", "chatgpt-account") else []
        for effort in efforts or [None]:
            alias = catalog.alias(catalog.selector(cat, key, effort))
            model = _mapping(line["wire"], alias)
            if line["efforts"] and (kind == "openai" or (kind == "chatgpt-account" and route == "key")):
                model["thinking"] = {"levels": line["efforts"]}
            models.append(model)
            if effort and (rule := catalog.effort_rule(cat, key, effort)):
                protocol, param, value = rule
                payload["override"].append({"models": [{"name": alias, "protocol": protocol}],
                                            "params": {param: value}})
            if provider.get("strip"):
                payload["filter"].append({"models": [{"name": alias, "protocol": "claude"}],
                                          "params": provider["strip"]})
    if models:
        listed = {model["alias"] for model in models}  # The user can add one of these names as a model.
        models.extend(_mapping(wire, wire) for wire in provider.get("passthrough", []) if wire not in listed)
    return models


def render(cat, keys, connected, settings):
    """Settings include the server_id, token and optional local catalog path, never saved as user settings."""
    groups = {"claude": [], "codex": [], COMPAT: []}
    aliases, excluded = {}, {}
    payload = {"override": [], "filter": []}
    for name, route in sorted(connected.items()):
        provider = cat.providers[name]
        kind = provider["kind"]
        models = _models(cat, provider, route, payload)
        if not models:  # An empty group would expose the entire upstream registry.
            continue
        pool = {"claude-account": "claude", "chatgpt-account": "codex"}.get(kind)
        if route == "account":
            aliases[pool] = [dict(model, fork=pool == "claude") for model in models]
            continue
        if pool:
            excluded[pool] = ["*"]
        endpoint = provider["key"] if pool else provider
        group = {"name": name, "base-url": endpoint["base_url"], "keys": [], "models": models}
        if route == "key":
            key = keys[provider.get("key_name") or endpoint["name"]]
            group["keys"].append({"api-key": key})
            if header := provider.get("key_header"):
                group["headers"] = {header: key}
        if pool == "codex":
            group["request-retry"] = 0
            group["disable-image-generation"] = "passthrough"
            group["keys"][0]["disable-codex-cloaking"] = True
        groups[pool or (COMPAT if kind == "openai" else "claude")].append(group)

    doc = {
        "config-version": 8,
        "models": {"catalog": settings.get("catalog", "")},
        "server": {"server-id": settings["server_id"], "host": HOST, "port": settings["port"],
                   "tls": {"enable": False}, "commercial-mode": True, "response-compression": {"enabled": False},
                   "discovery": {"enabled": False}, "kv-store": {"disabled": True}},
        "management": {"allow-remote": False, "secret-key": "", "disable-control-panel": True},
        "access": {"api-keys": [settings["token"]]},
        "routing": {"strategy": "fill-first", "session-affinity": True, "session-affinity-ttl": "24h",
                    "retry": {"request-retry": 0, "max-retry-credentials": 1, "max-retry-interval": 0},
                    "cooldown": {"disable-cooling": True, "save-cooldown-status": False}},
        "requests": {"proxy-url": settings.get("proxy") or "", "passthrough-headers": False,
                     "tls-handshake-timeout-seconds": 20, "payload": payload},
        "upstream": {"codex": {"websocket-compression": False, "upstream-request-compression": False}},
        "api-keys": groups,
        "oauth": {"auth-dir": str(util.data_dir() / "auth"), "model-alias": aliases, "excluded-models": excluded,
                  "providers": {"codex": {"header-defaults": {"user-agent": cat.codex["user_agent"]}}}},
        "observability": {"logs": {"debug": False, "logging-to-file": False},
                          "usage": {"usage-statistics-enabled": False}, "pprof": {"enable": False}},
        "plugins": {"enabled": False},
    }
    sentinel = "charmer-render-" + hashlib.sha256(util.dump_json(doc).encode()).hexdigest()[:8]
    groups[COMPAT].append({"name": "charmer-render", "base-url": "http://127.0.0.1:9/v1", "keys": [],
                           "models": [_mapping("charmer-render", sentinel)]})
    return doc, sentinel


def _catalog_file(extra):
    if not any(extra.values()):
        return ""
    source = binary().parent.parent.parent / "share/charmer/gateway-models.json"
    registry = util.read_json(source)
    if not registry:
        raise CharmerError("the gateway model list is missing", "reinstall charmer")
    changed = False
    for section in ("claude", "codex-team", "codex-plus", "codex-pro"):
        candidates = {m["id"]: m for m in extra[section.split("-")[0]]}
        missing = candidates.keys() - {m["id"] for m in registry[section]}
        if missing:
            registry[section].extend(candidates[key] for key in sorted(missing))
            changed = True
    if not changed:
        return ""
    data = util.dump_json(registry).encode()
    path = workdir() / f"models-{hashlib.sha256(data).hexdigest()[:8]}.json"
    if not path.exists():
        util.write_private(path, data)
    return str(path)


def _read_token():
    try:
        value = token_path().read_bytes().strip()
        if re.fullmatch(b"[a-f0-9]{64}", value):
            return value.decode()
    except OSError:
        pass
    raise CharmerError("the gateway token is missing or invalid", RESTART + " --new-token")


def _publish(running=False):
    from charmer import catalog, creds

    config = catalog.config()
    if not config.get("server_id") or not token_path().exists():
        # The first edit assigns the server id. Use its lock for the shared token too.
        with catalog.edit_config() as config:
            if not token_path().exists():
                util.write_private(token_path(), secrets.token_hex(32) + "\n")
    if running and _disk_port() != config["settings"]["port"]:
        # Keep the old port on disk until restart: the new listener might not be ours.
        raise CharmerError("the gateway port changed", RESTART)
    cat = catalog.load()
    settings = dict(config["settings"], server_id=config["server_id"], token=_read_token(),
                    catalog=_catalog_file(cat.gateway_models))
    doc, sentinel = render(cat, creds.keys(), creds.connected(cat), settings)
    data = util.dump_json(doc).encode()
    if not config_path().exists() or config_path().read_bytes() != data:
        util.write_private(config_path(), data)
    return doc, sentinel


def find():
    # Compare real paths, as binary() returns one: the home folder can be a link.
    installed = util.install_root().resolve() / "versions/*/libexec/charmer/cli-proxy-api"
    current = binary()
    for pid, uid, argv in util.processes():
        if uid != os.getuid() or "--config" not in (argv[0] if len(argv) == 1 else argv):
            continue
        exe = Path(argv[0].partition(" --config ")[0]).resolve()
        if exe != current and not exe.match(str(installed)):
            continue
        # Sign-in uses the same executable and config, but is not a server.
        if re.search(r" --(?:claude|codex-device)-login( |$)", " ".join(argv)):
            continue
        if util.has_args(argv, "--config", config_path()):
            return Gateway(pid, "ours", exe)
        if util.has_args(argv, "--config", util.config_dir() / "config.yaml"):
            return Gateway(pid, "charmer2", exe)


def _disk_port():
    return util.read_json(config_path(), {}).get("server", {}).get("port")


def _mature(gateway):
    # A competing start that lost the port exits in well under a second.
    if sys.platform.startswith("linux"):
        try:
            fields = Path(f"/proc/{gateway.pid}/stat").read_text().rsplit(")", 1)[1].split()
            if time.clock_gettime(time.CLOCK_BOOTTIME) - int(fields[19]) / os.sysconf("SC_CLK_TCK") >= 1:
                return True
        except OSError:
            return False
    else:
        elapsed = subprocess.run(["ps", "-p", str(gateway.pid), "-o", "etime="], capture_output=True).stdout.strip()
        if elapsed and elapsed != b"00:00":
            return True
    time.sleep(1)
    return find() == gateway


def _listening(port):
    with socket.socket() as sock:
        sock.settimeout(1.5)
        return sock.connect_ex((HOST, port)) == 0


def _get(port, path, headers=None):
    conn = http.client.HTTPConnection(HOST, port, timeout=1.5)
    try:
        conn.request("GET", path, headers=headers or {})
        response = conn.getresponse()
        return response.status, response.read()
    except (OSError, http.client.HTTPException):
        return None, b""
    finally:
        conn.close()


def _healthy(gateway, port):
    return (gateway and gateway.kind == "ours" and _disk_port() == port and _mature(gateway)
            and _get(port, "/healthz")[0] == 200)


def _ids(port):
    # No client identity headers: the gateway would hide some aliases.
    code, raw = _get(port, "/v1/models", {"Authorization": "Bearer " + _read_token()})
    if code == 401:
        raise CharmerError("the gateway rejected its token (401)", RESTART)
    if code == 200:
        try:
            return {model["id"] for model in json.loads(raw)["data"]}
        except (ValueError, TypeError, KeyError):
            pass
    return set()


def served():
    port = _port()
    return _ids(port) if _healthy(find(), port) else set()


def apply():
    gateway = find()
    running = gateway and gateway.kind == "ours"
    _, sentinel = _publish(running)
    if not running:
        return "not running"
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            if sentinel in served():
                return "applied"
        except CharmerError:
            pass  # The previous configuration may still reject the new token.
        time.sleep(0.1)
    raise CharmerError("the running gateway did not take the change", "restart it: " + RESTART)


def child_env():
    env = {"HOME": str(util.home()), "PATH": "/usr/bin:/bin", "TZ": "UTC"}
    for name in os.environ:
        if name.startswith("LC_") or name in ("LANG", "TMPDIR", "SSL_CERT_FILE", "SSL_CERT_DIR"):
            env[name] = os.environ[name]
    return env


def _wsl():
    return "microsoft" in os.uname().release.lower() or "WSL_DISTRO_NAME" in os.environ


def _argv():
    if _wsl():
        folder = workdir().resolve()
        for row in Path("/proc/mounts").read_text().splitlines():
            mount, kind = row.split()[1:3]
            if kind in ("drvfs", "9p", "virtiofs") and folder.is_relative_to(mount.replace(r"\040", " ")):
                raise CharmerError("the gateway folder is on a Windows drive", "move it to the Linux filesystem")
    if (workdir() / ".env").exists():
        raise CharmerError("the gateway would load a .env file", f"move .env out of {util.clean(workdir())}")
    for folder in (util.state_dir(), workdir(), util.data_dir(), util.data_dir() / "auth"):
        util.private_dir(folder)
    return [str(binary()), "--config", str(config_path()), "--local-model"]


def login_argv(pool, no_browser=False):
    argv = _argv() + [{"claude": "--claude-login", "codex": "--codex-device-login"}[pool]]
    if pool == "claude":
        remote = os.getenv("SSH_CONNECTION") or os.getenv("SSH_TTY")
        display = sys.platform == "darwin" or os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")
        if _wsl():
            display = shutil.which("wslview") or shutil.which("xdg-open")
        no_browser = no_browser or remote or not display
    if no_browser:
        argv.append("--no-browser")
    return argv


def _prepare():
    argv = _argv()
    doc, sentinel = _publish()
    for path in workdir().glob("models-*.json"):
        if str(path) != doc["models"]["catalog"]:
            path.unlink(missing_ok=True)
    log = workdir() / "gateway.log"
    if log.exists() and log.stat().st_size > 8 << 20:
        log.replace(workdir() / "gateway.log.1")
    return argv, doc, sentinel


def run():
    if find():
        raise CharmerError("the gateway is already running", "charmer gateway stop")
    argv, _, _ = _prepare()
    os.chdir(workdir())
    os.execve(argv[0], argv, child_env())


def _taken(port):
    raise CharmerError(f"port {port} is used by another program; charmer sent nothing to it",
                       "stop that program or change the port in Settings")


def _start():
    from charmer import creds

    argv, doc, sentinel = _prepare()
    port = doc["server"]["port"]
    accounts = {m["alias"] for pool, models in doc["oauth"]["model-alias"].items()
                if creds.accounts(pool) for m in models}
    log = workdir() / "gateway.log"
    log.touch(mode=0o600)
    with log.open("ab") as output:
        child = subprocess.Popen(argv, cwd=workdir(), env=child_env(), stdin=subprocess.DEVNULL,
                                 stdout=output, stderr=output, start_new_session=True)
    started = time.monotonic()
    while time.monotonic() - started < 45:
        if child.poll() is not None:
            if _healthy(find(), port):  # The other starter won the port.
                return
            cause = logs(4)
            if "address already in use" in cause:
                _taken(port)
            raise CharmerError(f"the gateway exited: {cause}", "charmer gateway logs")
        if time.monotonic() - started >= 1 and _get(port, "/healthz")[0] == 200 and child.poll() is None:
            ids = _ids(port)
            if sentinel in ids and (not accounts or accounts & ids):
                return
        time.sleep(0.1)
    raise CharmerError("the gateway was not ready after 45 seconds", "charmer gateway logs")


def _takeover(interactive, yes):
    from charmer import importer

    if not importer.takeover(interactive, yes=yes):
        raise CharmerError("charmer 2's gateway is still running for older sessions", "run charmer once in a terminal")


def ensure(interactive=False, *, automatic=False, yes=False):
    history = workdir() / "starts.json"
    if not automatic and history.exists():
        util.write_json(history, [])
    gateway = find()
    port = _port()
    if gateway and gateway.kind == "ours":
        if _healthy(gateway, port):
            return
        raise CharmerError("the gateway is not answering on the configured port", RESTART)
    if gateway:
        _takeover(interactive, yes)
    if _listening(port):
        _taken(port)
    if automatic:
        now = time.time()
        recent = [t for t in util.read_json(history, []) if now - t < 600]
        if len(recent) >= 3:
            raise CharmerError("the gateway already started 3 times in 10 minutes", "charmer gateway start")
        util.write_json(history, recent + [now])
    _start()


def token():
    ensure(automatic=True)
    if "ANTHROPIC_BASE_URL" in os.environ and os.environ["ANTHROPIC_BASE_URL"] != base_url():
        raise CharmerError("this session uses a different gateway address", "resume it with charmer -r")
    return _read_token()


def terminate(proc):
    try:
        os.kill(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    deadline = time.monotonic() + 30
    while find() == proc:
        if time.monotonic() >= deadline:
            raise CharmerError("the gateway did not stop after 30 seconds", "charmer gateway status")
        time.sleep(0.1)


def stop(yes=False):
    gateway = find()
    if not gateway:
        return
    if gateway.kind == "charmer2":
        return _takeover(sys.stdin.isatty(), yes)
    terminate(gateway)


def restart(new_token=False, yes=False):
    stop(yes=yes)
    if new_token:
        util.write_private(token_path(), secrets.token_hex(32) + "\n")
    ensure(yes=yes)


def status():
    gateway = find()
    result = {"state": "stopped", "pid": None, "endpoint": base_url(), "version": None,
              "served": 0, "restart_pending": None}
    if not gateway:
        if _listening(_port()):
            result["state"] = "foreign port"
        return result
    result["pid"] = gateway.pid
    bundle = gateway.exe.parent.parent.parent
    manifest = util.read_json(bundle / "MANIFEST.json", {})
    version = bundle.name if bundle.parent == util.install_root().resolve() / "versions" else "source"
    result["version"] = manifest.get("gateway", {}).get("version", version)
    if gateway.kind == "charmer2":
        result["state"] = "charmer 2 gateway"
        return result
    result["state"] = "running"
    try:
        ids = served()
        result["served"] = sum(not name.startswith("charmer-render-") for name in ids)
        groups = (util.read_json(config_path()) or {}).get("api-keys", {}).get(COMPAT, [])
        if not ids or not groups or groups[-1]["models"][0]["alias"] not in ids:
            result["restart_pending"] = "the gateway configuration is not current"
    except CharmerError as exc:
        result["restart_pending"] = exc.message
    if gateway.exe != binary():
        result["restart_pending"] = "the installed gateway changed"
    return result


def logs(n):
    try:
        with (workdir() / "gateway.log").open(errors="replace") as log:
            text = util.clean("".join(deque(log, maxlen=n)), newlines=True)
    except FileNotFoundError:
        return ""
    for groups in util.read_json(config_path(), {}).get("api-keys", {}).values():
        for group in groups:
            for key in group["keys"]:
                text = text.replace(key["api-key"], "[masked]")
    return re.sub(r'''(?i)(?:bearer +|x-api-key["' :=]+|sk-)[^\s,"'\]]+|[a-z0-9+/_-]{32,}=*''', "[masked]", text)
