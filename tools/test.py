#!/usr/bin/env python3
"""Run charmer's tests in a private HOME with a scrubbed environment.

  python3 tools/test.py                         every unit test (tests/unit)
  python3 tools/test.py tests/unit/test_util.py one file (or several)
  python3 tools/test.py --claude PATH …         also hand the end-to-end tests a pinned Claude Code copy

Any connection a test makes to a forbidden port (8316, 8317 and CHARMER_TEST_FORBID, comma-separated) fails the run:
those are where a real gateway may listen.
"""

import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

TRIPWIRE = '''
import os, socket
_FORBID = {int(p) for p in os.environ.get("CHARMER_TEST_FORBID", "").split(",") if p}
_MARK = os.environ.get("CHARMER_TEST_TRIPWIRE", "")

def _check(address):
    if isinstance(address, tuple) and len(address) >= 2 and address[1] in _FORBID:
        if _MARK:
            with open(_MARK, "a") as f:
                f.write(f"connection to port {address[1]}\\n")
        raise ConnectionRefusedError(f"tests may not connect to port {address[1]}")

_connect, _connect_ex, _create = socket.socket.connect, socket.socket.connect_ex, socket.create_connection
socket.socket.connect = lambda self, a: (_check(a), _connect(self, a))[1]
socket.socket.connect_ex = lambda self, a: (_check(a), _connect_ex(self, a))[1]
socket.create_connection = lambda a, *args, **kw: (_check(a), _create(a, *args, **kw))[1]
'''


def scrubbed_env(work):
    env = {}
    for name, value in os.environ.items():
        if name.startswith(("XDG_", "CLAUDE_", "ANTHROPIC_")) or name in ("CLAUDECODE", "PYTHONHOME", "PYTHONSTARTUP"):
            continue
        if name.startswith("CHARMER_") and not name.startswith("CHARMER_TEST_"):
            continue
        env[name] = value
    forbid = {"8316", "8317", *filter(None, os.environ.get("CHARMER_TEST_FORBID", "").split(","))}
    env.update(HOME=str(work / "home"), TMPDIR=str(work / "tmp"), PYTHONDONTWRITEBYTECODE="1",
               PYTHONPATH=os.pathsep.join([str(work / "guard"), str(ROOT / "src")]),
               CHARMER_TEST_FORBID=",".join(sorted(forbid)), CHARMER_TEST_TRIPWIRE=str(work / "tripwire"),
               DISABLE_AUTOUPDATER="1", DISABLE_UPDATES="1")
    return env


def claude_platform():
    system = {"Linux": "linux", "Darwin": "darwin"}[platform.system()]
    machine = {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64", "arm64": "arm64"}[platform.machine().lower()]
    return f"{system}-{machine}"


def check_claude(path):
    pin = json.loads((ROOT / "src/charmer/data/catalog/native-contract.json").read_text())
    entry = pin["verified"][0]
    want = entry["platforms"][claude_platform()]
    data = Path(path).read_bytes()
    if len(data) != want["size"] or hashlib.sha256(data).hexdigest() != want["sha256"]:
        sys.exit(f"{path} is not the pinned Claude Code {entry['version']} for {claude_platform()}")
    return entry["version"]


def main(argv):
    claude = None
    if "--claude" in argv:
        i = argv.index("--claude")
        claude = argv[i + 1]
        del argv[i:i + 2]
    work = Path(tempfile.mkdtemp(prefix="charmer-test-"))
    try:
        for sub in ("home", "tmp", "guard"):
            (work / sub).mkdir(mode=0o700)
        (work / "guard" / "sitecustomize.py").write_text(TRIPWIRE)
        env = scrubbed_env(work)
        if claude:
            env["CHARMER_TEST_CLAUDE"] = str(Path(claude).resolve())
            env["CHARMER_TEST_CLAUDE_VERSION"] = check_claude(claude)
        if argv:
            cmd = [sys.executable, "-m", "unittest", *argv]
        else:
            cmd = [sys.executable, "-m", "unittest", "discover", "-s", "tests/unit", "-t", "."]
        status = subprocess.run(cmd, cwd=ROOT, env=env, check=False).returncode
        tripwire = work / "tripwire"
        if tripwire.exists():
            print("tools/test.py: a test connected to a forbidden port:\n" + tripwire.read_text(), file=sys.stderr)
            status = status or 1
        return status
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
