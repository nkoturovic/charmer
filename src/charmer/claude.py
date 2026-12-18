import hashlib
import os
import platform
import re
import shutil
from pathlib import Path
from typing import NamedTuple

from charmer import net, util
from charmer.util import CharmerError

CONTRACT = Path(__file__).parent / "data/catalog/native-contract.json"


class Pin(NamedTuple):
    version: str
    sha256: str
    size: int


def host():
    cpu = {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64", "arm64": "arm64"}
    return f"{platform.system().lower()}-{cpu[platform.machine().lower()]}"


def pin(contract=None):
    entry = util.read_json(contract or CONTRACT)["verified"][0]
    record = entry["platforms"][host()]
    return Pin(entry["version"], record["sha256"], record["size"])


def path(wanted=None):
    return util.data_dir() / "claude" / (wanted or pin()).version / "claude"


def _matches(file, wanted, full=True):
    if not file.is_file() or file.stat().st_size != wanted.size:
        return False
    if not full:
        return True
    with file.open("rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest() == wanted.sha256


def _ready(file, wanted, full):
    return (not file.parent.is_symlink() and not file.is_symlink()
            and os.access(file, os.X_OK) and _matches(file, wanted, full))


def verify(full=False):
    wanted = pin()
    if not _ready(path(wanted), wanted, full):
        raise CharmerError(f"charmer needs its own copy of Claude Code {wanted.version}.", "Run: charmer claude")


def _local(version):
    yield util.home() / ".local/share/claude/versions" / version
    command = shutil.which("claude")
    if command:
        file = Path(command).resolve()
        if file.parent.name == version:
            yield file


def _fetch(wanted, part, confirm, progress):
    question = f"Download Claude Code {wanted.version}, {wanted.size / 1e6:.0f} MB, from downloads.claude.ai?"
    if not confirm or not confirm(question):
        raise CharmerError("Claude Code was not downloaded.", "Run: charmer claude --from FILE")
    url = f"https://downloads.claude.ai/claude-code-releases/{wanted.version}/{host()}/claude"
    for attempt in range(3):
        try:
            net.download(url, part, wanted.size, wanted.sha256, progress)
            return
        except CharmerError:
            if attempt == 2:
                raise


def ensure(source=None, confirm=None, *, wanted=None, progress=None):
    wanted = wanted or pin()
    dest = path(wanted)
    if dest.parent.is_symlink() or dest.parent.parent.is_symlink():
        raise CharmerError("The Claude Code copy folder is a link.", "Move the link aside and run: charmer claude")
    util.private_dir(util.data_dir())
    with util.lock(dest.parent.parent / f".acquire-{wanted.version}.lock"):
        if source is None:
            if _ready(dest, wanted, True):
                return dest
            source = next((p for p in _local(wanted.version) if _matches(p, wanted)), None)
        util.private_dir(dest.parent)
        part = dest.with_name("claude.part")
        part.unlink(missing_ok=True)
        try:
            if source is None:
                _fetch(wanted, part, confirm, progress)
            else:
                net.download(Path(source), part, wanted.size, wanted.sha256)
            part.chmod(0o755)
            part.replace(dest)
        except OSError as exc:
            raise CharmerError(f"Could not copy Claude Code: {util.clean(exc)}",
                               "Check the file and free space.") from None
        finally:
            part.unlink(missing_ok=True)
    return dest


def prune():
    root = util.data_dir() / "claude"
    if not root.is_dir() or root.is_symlink():
        return
    keep = set()
    for name in ("current", "previous"):
        manifest = util.read_json(util.install_root() / name / "MANIFEST.json")
        if manifest:
            keep.add(manifest["claude_code"]["version"])
    if not keep:
        keep.add(pin().version)
    commands = [argv[0] for _, uid, argv in util.processes() if uid == os.getuid() and argv]
    for folder in root.iterdir():
        if folder.name in keep or not re.fullmatch(r"\d+\.\d+\.\d+", folder.name):
            continue
        if folder.is_dir() and not folder.is_symlink() and not any(cmd.startswith(f"{folder}/") for cmd in commands):
            shutil.rmtree(folder)
