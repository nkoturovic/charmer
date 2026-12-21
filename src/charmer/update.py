import gzip
import hashlib
import json
import os
import posixpath
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import NamedTuple

from charmer import claude, net, util
from charmer.util import CharmerError

RELEASES = "https://github.com/nkoturovic/charmer/releases"
INSTALL = f"curl -fsSLO {RELEASES}/latest/download/install.sh && sh install.sh"
SIGNERS = Path(__file__).parent / "data/release-trust/allowed_signers"
MARKER = "# charmer installer launcher"
EXPORT = 'export PATH="$HOME/.local/bin:$PATH"'
PATH_LINE = EXPORT + " # added by the charmer installer\n"
PROFILES = {"bash": ".bashrc", "zsh": ".zshrc", "fish": None}
VERSION = r"[0-9]+\.[0-9]+\.[0-9]+"
RETRY = "get a fresh copy of the release and try again"


class Installed(NamedTuple):
    version: str
    target: str
    previous: str | None


class Release(NamedTuple):
    version: str
    from_dir: Path | None


def installed():
    root = util.install_root()
    current = util.read_json(root / "current/MANIFEST.json")
    if not current:
        raise CharmerError("charmer is not installed", INSTALL)
    previous = util.read_json(root / "previous/MANIFEST.json", {}).get("version")
    return Installed(current["version"], current["target"], previous if previous != current["version"] else None)


def _fetch(name, directory, version=None):
    if directory is None:
        base = f"download/v{version}" if version else "latest/download"
        return net.get(f"{RELEASES}/{base}/{name}", hosts=net.GITHUB)
    try:
        with (Path(directory) / name).open("rb") as file:
            data = file.read((1 << 20) + 1)
    except OSError:
        raise CharmerError(f"could not read {name}", "check the release folder") from None
    if len(data) > 1 << 20:
        raise CharmerError(f"release file {name} is too large", RETRY)
    return data


def _manifest(raw):
    try:
        doc = json.loads(raw)
        if doc["format"] == 1 and doc["name"] == "charmer" and re.fullmatch(VERSION, doc["version"]):
            return doc
    except (ValueError, TypeError, KeyError):
        pass
    raise CharmerError("invalid charmer release manifest", RETRY)


def _newer(version, old):
    return tuple(map(int, version.split("."))) > tuple(map(int, old.split(".")))


def check(from_dir=None):
    current = installed()
    version = _manifest(_fetch("MANIFEST.json", from_dir))["version"]
    if _newer(version, current.version):
        return Release(version, Path(from_dir) if from_dir else None)


def verify_signature(data, signature, namespace="charmer-release"):
    try:
        result = subprocess.run(["ssh-keygen", "-Y", "verify", "-f", SIGNERS, "-I", "release@charmer",
                                 "-n", namespace, "-s", signature], input=data, capture_output=True)
    except OSError:
        result = None
    if result is None or b"option -- Y" in result.stderr or b"option -- 'Y'" in result.stderr:
        raise CharmerError("charmer checks updates with ssh-keygen (OpenSSH 8.1 or later); "
                           "install it, or run the installer", INSTALL)
    if result.returncode:
        raise CharmerError("the signature did not verify; nothing was installed", RETRY)


def _sums(raw):
    sums = {}
    for line in raw.splitlines():
        entry = re.fullmatch(rb"([a-f0-9]{64})  ([a-zA-Z0-9][a-zA-Z0-9._+-]*)", line)
        if not entry or entry[2].decode() in sums:
            raise CharmerError("invalid release checksums", RETRY)
        sums[entry[2].decode()] = entry[1].decode()
    return sums


def _verified(release, current, work):
    version, directory = release
    signature = work / "SHA256SUMS.sshsig"
    signature.write_bytes(_fetch(signature.name, directory, version))
    raw = _fetch("SHA256SUMS", directory, version)
    verify_signature(raw, signature)
    sums = _sums(raw)
    raw = _fetch("MANIFEST.json", directory, version)
    if hashlib.sha256(raw).hexdigest() != sums.get("MANIFEST.json"):
        raise CharmerError("the manifest does not match the signed checksum", RETRY)
    doc = _manifest(raw)
    name = f"charmer-{version}-{current.target}.tar.gz"
    asset = doc.get("assets", {}).get(name)
    if not asset or asset.get("target") != current.target or asset.get("sha256") != sums.get(name):
        raise CharmerError(f"no matching signed bundle for {util.clean(current.target)}", RETRY)
    if doc["version"] != version or doc.get("state_format") != 4 or not _newer(version, current.version):
        raise CharmerError("the release is not a compatible newer version", "charmer update --check")
    client = doc.get("claude_code", {})
    record = client.get("platforms", {}).get(claude.host(), {})
    hashes = [asset.get(key, "") for key in ("sha256", "tar_sha256", "gateway_sha256")]
    if (not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", doc.get("release_date", ""))
            or not re.fullmatch(VERSION, client.get("version", ""))
            or not all(re.fullmatch("[0-9a-f]{64}", h) for h in hashes + [record.get("sha256", "")])
            or not all(type(size) is int and size > 0 for size in (asset.get("size"), record.get("size")))):
        raise CharmerError("invalid release date, file size or checksum", RETRY)
    return doc, name, asset, claude.Pin(client["version"], record["sha256"], record["size"])


def _unpack(archive, folder, doc, asset):
    top = archive.name.removesuffix(".tar.gz")
    with gzip.open(archive, "rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != asset["tar_sha256"]:
            raise CharmerError("the unpacked archive checksum differs", RETRY)
    with tarfile.open(archive, "r:gz") as tar:
        for member in tar:
            name = member.name
            if member.issym():
                name = posixpath.normpath(posixpath.join(posixpath.dirname(name), member.linkname))
            if (member.name.split("/")[0] != top or posixpath.normpath(member.name) != member.name
                    or name.split("/")[0] != top or not (member.isfile() or member.isdir() or member.issym())):
                raise CharmerError("the bundle contains an invalid file or link", RETRY)
        tar.extractall(folder, filter="data")
    bundle = folder / top
    inner = util.read_json(bundle / "MANIFEST.json", {})
    fields = ("name", "format", "version", "release_date", "state_format")
    if (any(inner.get(k) != doc[k] for k in fields) or inner.get("target") != asset["target"]
            or inner.get("claude_code", {}).get("version") != doc["claude_code"]["version"]
            or inner.get("gateway", {}).get("sha256") != asset["gateway_sha256"]):
        raise CharmerError("the bundle does not match the release manifest", RETRY)
    test = subprocess.run([bundle / "runtime/python/bin/python3", "-I", "-c", "print('ok')"],
                          capture_output=True, timeout=60, env={"PATH": os.defpath, "LC_ALL": "C"})
    if test.returncode or test.stdout.strip() != b"ok":
        raise CharmerError("the new version cannot run on this computer", RETRY)
    return bundle


@contextmanager
def _locked():
    if "CLAUDECODE" in os.environ or "CHARMER_MANAGED_ID" in os.environ:
        raise CharmerError("cannot change the installation inside a session", "use a separate terminal")
    util.private_dir(util.data_dir())
    root = util.install_root()
    with util.lock(root / "install.lock"):
        pid = root / ".lock/pid"
        if pid.is_file() and pid.read_text().strip() in {str(p) for p, _, _ in util.processes()}:
            raise CharmerError("charmer 2 is updating", "wait for it to finish and try again")
        yield root


@contextmanager
def _staging():
    with _locked() as root:
        work = root / f".staging-{os.getpid()}"
        work.mkdir(mode=0o700)
        try:
            yield work
        except (OSError, tarfile.TarError, EOFError, subprocess.TimeoutExpired) as exc:
            raise CharmerError(f"installation failed: {util.clean(exc)}", "check the files and free space") from None
        finally:
            with suppress(OSError):  # What stays behind does no harm. It must not make a finished update look failed.
                shutil.rmtree(work)


def _switch(root, old, new):
    # If interrupted, two equal links mean there is no rollback yet.
    for link, version in (("previous", old), ("current", new)):
        if version:
            temp = root / ".next"
            temp.unlink(missing_ok=True)
            temp.symlink_to(f"versions/{version}")
            temp.replace(root / link)


def _in_use(folder):
    from charmer import gateway
    running = gateway.find()
    return running and Path(running.exe).is_relative_to(folder.resolve())


def _publish(bundle, version):
    root = util.install_root()
    versions = util.private_dir(root / "versions")
    old = util.read_json(root / "current/MANIFEST.json", {}).get("version")
    dest = versions / version
    if dest.exists() and _in_use(dest):
        raise CharmerError("the gateway is running from this version", "charmer gateway stop")
    os.sync()
    if dest.exists():
        dest.rename(bundle.parent / "replaced")
    bundle.rename(dest)
    if old != version:
        _switch(root, old, version)
    keep = {version, installed().previous}
    for folder in versions.iterdir():
        if folder.name not in keep and re.fullmatch(VERSION, folder.name) and not _in_use(folder):
            shutil.rmtree(folder)
    claude.prune()


def _install(release, confirm, progress):
    with _staging() as work:
        current = installed()
        doc, name, asset, wanted = _verified(release, current, work)
        changed = wanted != claude.pin()
        plan = f"Update charmer {current.version} to {release.version} ({asset['size'] / 1e6:.0f} MB)?"
        if changed:
            plan += f" Also downloads Claude Code {wanted.version} ({wanted.size / 1e6:.0f} MB)."
        if not confirm(util.clean(plan + " The gateway keeps running until you restart it.")):
            return
        source = release.from_dir / name if release.from_dir else f"{RELEASES}/download/v{release.version}/{name}"
        net.download(source, work / name, asset["size"], asset["sha256"], progress)
        bundle = _unpack(work / name, work / "unpacked", doc, asset)
        contract = next(bundle.glob("lib/python3*/site-packages/charmer/data/catalog/native-contract.json"), None)
        if not contract or claude.pin(contract) != wanted:
            raise CharmerError("the Claude Code version in the bundle differs from the signed release", RETRY)
        if changed:
            claude.ensure(wanted=wanted, confirm=lambda _: True, progress=progress)
        _publish(bundle, release.version)
    return True


def apply(release, confirm, *, progress=None):
    try:
        if not _install(release, confirm, progress):
            return
    except (KeyboardInterrupt, CharmerError):
        if installed().version != release.version:
            raise  # Otherwise the new version is in place, and only tidying up was cut short.
    return (f"Updated to {release.version}. The gateway still runs the old version "
            "until you restart it: charmer gateway restart. To go back: charmer update --rollback.")


def _idle():
    running = [p.name for p in (util.state_dir() / "scopes").glob("*") if util.session_pid(p)]
    if running:
        raise CharmerError(f"sessions still running: {util.clean(', '.join(running))}", "exit them and try again")


def _unit(*args):
    command = ["systemctl", "--user", *args, "charmer-gateway.service"]
    if shutil.which("systemctl") and subprocess.run(command, capture_output=True).returncode:
        raise CharmerError("could not change charmer 2's gateway service", shlex.join(command))


def rollback(confirm):
    with _locked() as root:
        current, _, previous = installed()
        if not previous:
            raise CharmerError("no previous version is installed", "charmer update --check")
        legacy = previous.startswith("2.")
        plan = f"Go back to charmer {previous}?"
        if legacy:
            plan += (" It uses its own profiles, providers and sessions as they were when you updated."
                     " Changes in charmer 3 stay in charmer.json. Sessions started in charmer 3 will not be listed.")
        if not confirm(util.clean(plan)):
            return
        if legacy:
            from charmer import gateway
            _idle()
            running = gateway.find()
            if running and running.kind == "ours":  # charmer 2's own gateway keeps serving the version we return to
                gateway.terminate(running)
        _switch(root, current, previous)
        if legacy:
            imported = util.read_json(util.config_dir() / "charmer.json", {}).get("imported", {})
            if imported.get("unit_disabled"):
                _unit("enable")
            if imported.get("unit_stopped"):
                _unit("start")
            return ("Run: charmer gateway restart, then charmer doctor --repair-all. "
                    "charmer update --rollback returns to charmer 3.")
        return f"Back on charmer {util.clean(previous)}. Run: charmer gateway restart"


def _marked(path):
    return not path.is_symlink() and path.is_file() and MARKER.encode() in path.read_bytes().splitlines()


def _path_line(profile, remove=False):
    path = util.home() / profile
    if path.is_symlink():
        return
    contents = path.read_bytes() if path.exists() else b""
    lines = contents.splitlines(keepends=True)
    line = PATH_LINE.encode()
    if remove and line in lines:
        path.write_bytes(b"".join(item for item in lines if item != line))
    elif not remove and line not in lines:
        with path.open("ab") as file:
            if contents and not contents.endswith(b"\n"):
                file.write(b"\n")
            file.write(line)


def self_install(bundle_dir):
    bundle = Path(bundle_dir)
    version = _manifest((bundle / "MANIFEST.json").read_bytes())["version"]
    shim = util.home() / ".local/bin/charmer"
    with _staging() as work:
        if (shim.exists() or shim.is_symlink()) and not _marked(shim):
            raise CharmerError(f"charmer did not write {util.clean(shim)}", "move it aside and try again")
        staged = shutil.copytree(bundle, work / "bundle", symlinks=True)
        shim.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=shim.parent) as tmp:
            command = shlex.quote(str(util.install_root() / "current/bin/charmer"))
            launcher = Path(tmp) / "charmer"
            launcher.write_text(f'#!/bin/sh\n{MARKER}\nexec {command} "$@"\n')
            launcher.chmod(0o755)
            _publish(staged, version)
            launcher.replace(shim)
    if shim.parent not in map(Path, os.get_exec_path()):
        profile = PROFILES.get(Path(os.getenv("SHELL", "")).name, ".profile")
        print(f"For this terminal: {EXPORT}" if profile else "Run: fish_add_path ~/.local/bin")
        if profile and not os.getenv("CHARMER_NO_MODIFY_PATH"):
            _path_line(profile)
    print("Run: charmer")


def _remove(path, keep=None):
    if path == keep:
        return
    if path.is_symlink() or not path.is_dir():
        path.unlink(missing_ok=True)
    elif keep and keep.is_relative_to(path):
        for child in path.iterdir():
            _remove(child, keep)
    else:
        shutil.rmtree(path)


def uninstall(keep_credentials, confirm, yes=False):
    from charmer import creds, gateway
    _idle()
    key = Path(os.path.abspath(creds.key_path()))
    config = util.config_dir()
    if config.is_symlink() or util.data_dir().is_symlink():
        raise CharmerError("a charmer folder is a symbolic link", "move the link aside before uninstalling")
    kept = []
    print("Remove charmer, its sessions, settings and Claude Code copies. Stop the gateway.", file=sys.stderr)
    if not key.is_relative_to(config):
        print(f"Keeping the external key file: {util.clean(key)}", file=sys.stderr)
        kept.append(f"external key file {util.clean(key)}")
    if not yes and not confirm("Uninstall charmer?"):
        return
    if (util.home() / ".config/systemd/user/charmer-gateway.service").exists():
        _unit("disable", "--now")
    gateway.stop(yes=yes)
    for name in ("charmer", "charmer-proxy"):
        shim = util.home() / ".local/bin" / name
        if _marked(shim):
            shim.unlink()
    for name in (".profile", ".bashrc", ".zshrc"):
        _path_line(name, remove=True)
    for folder in (util.install_root(), util.state_dir(), util.data_dir() / "claude"):
        _remove(folder, key)
    protected = {"api-key", "previous-key", "config.yaml", "gateway.json", "secrets"}
    for path in config.glob("*"):
        if path.name not in protected and not path.name.startswith("management-key"):
            _remove(path, key)
    question = ("Also delete the keys and sign-ins? (the token, the key file inside charmer's folder, "
                "the account records, the old gateway configuration)")
    if not keep_credentials and confirm(question):
        _remove(config)
        _remove(util.data_dir() / "auth", key)
        for path in util.data_dir().glob("auth.signed-out.*"):
            _remove(path, key)
    else:
        kept.append("keys and sign-ins")
    return "charmer is uninstalled; kept: " + (", ".join(kept) or "nothing")
