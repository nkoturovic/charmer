"""Small helpers every module uses: folders, private files, locks, processes, text."""

import contextlib
import datetime
import fcntl
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unicodedata
from pathlib import Path


class CharmerError(Exception):
    """An error the user can act on: what happened, and the one next step."""

    def __init__(self, message, fix=None):
        super().__init__(message)
        self.message = message
        self.fix = fix


def home():
    return Path(os.path.expanduser("~"))


def config_dir():
    return home() / ".config" / "charmer"


def state_dir():
    return home() / ".local" / "state" / "charmer"


def data_dir():
    return home() / ".local" / "share" / "charmer"


def install_root():
    return data_dir() / "install"


def launcher():
    """The command sessions call back into: the stable path of the installed launcher."""
    given = os.environ.get("CHARMER_LAUNCHER")
    if given:
        return given
    return str(Path(__file__).resolve().parents[2] / "bin" / "charmer")


def private_dir(path):
    """Create the missing folders of `path` with mode 0700; existing folders keep their mode."""
    path = Path(path)
    missing = []
    folder = path
    while not folder.exists():
        missing.append(folder)
        folder = folder.parent
    for folder in reversed(missing):
        with contextlib.suppress(FileExistsError):
            folder.mkdir(mode=0o700)
            os.chmod(folder, 0o700)  # mkdir's mode is reduced by the umask
    return path


def write_private(path, data):
    """Replace a file atomically with mode 0600 (temp file, fsync, rename)."""
    path = Path(path)
    private_dir(path.parent)
    if isinstance(data, str):
        data = data.encode()
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        os.fchmod(fd, 0o600)
        os.write(fd, data)
        os.fsync(fd)
        os.close(fd)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.close(fd)
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    dirfd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(dirfd)
    finally:
        os.close(dirfd)


def dump_json(obj, compact=False):
    if compact:
        return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n"
    return json.dumps(obj, sort_keys=True, indent=1, ensure_ascii=False) + "\n"


def read_json(path, default=None):
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return default
    try:
        return json.loads(text)
    except ValueError as exc:
        raise CharmerError(f"{path} is not valid JSON ({exc})", f"fix or remove {path}") from None


def write_json(path, obj, compact=False):
    write_private(path, dump_json(obj, compact))


@contextlib.contextmanager
def lock(path, wait=10.0):
    """Hold an exclusive flock on `path` (created 0600) for the duration of the block."""
    path = Path(path)
    private_dir(path.parent)
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise CharmerError(f"{path.name} is held by another charmer command",
                                       "wait for it to finish, then try again") from None
                time.sleep(0.05)
        yield
    finally:
        os.close(fd)


def processes():
    """[(pid, uid, argv)] of the processes we can see. On macOS argv is one command string."""
    found = []
    if sys.platform.startswith("linux"):
        for entry in os.scandir("/proc"):
            if not entry.name.isdigit():
                continue
            try:
                raw = Path(entry.path, "cmdline").read_bytes()
                uid = os.stat(entry.path).st_uid
            except OSError:
                continue  # the process ended, or it is not ours to read
            if raw:
                argv = [part.decode("utf-8", "replace") for part in raw.rstrip(b"\0").split(b"\0")]
                found.append((int(entry.name), uid, argv))
        return found
    out = subprocess.run(["ps", "-axww", "-o", "pid=,uid=,command="], capture_output=True, text=True,
                         check=False).stdout
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
            found.append((int(parts[0]), int(parts[1]), [parts[2]]))
    return found


def has_args(argv, flag, value):
    """Whether `flag value` appears in argv (exact elements; on macOS, in the command string)."""
    if len(argv) == 1 and " " in argv[0]:
        return re.search(re.escape(f"{flag} {value}") + r"(\s|$)", argv[0]) is not None
    return any(argv[i] == flag and argv[i + 1] == str(value) for i in range(len(argv) - 1))


def session_pid(scope_dir):
    """The pid of this user's Claude Code process running with this scope folder, or None."""
    me = os.getuid()
    for pid, uid, argv in processes():
        if uid == me and has_args(argv, "--add-dir", scope_dir):
            return pid
    return None


_CONTROL = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f‎‏‪-‮⁦-⁩]")


def clean(text, newlines=False):
    """Text safe to draw: no control or escape characters, no bidi overrides."""
    text = str(text).replace("\t", " ")
    if not newlines:
        text = text.replace("\r", " ").replace("\n", " ")
    return _CONTROL.sub("", text)


def cells(text):
    """Terminal width of text: wide characters take two cells, combining marks none."""
    width = 0
    for char in text:
        if unicodedata.combining(char):
            continue
        width += 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
    return width


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
