#!/usr/bin/env python3
"""One turn per explicitly approved row. Install the candidate and pinned client in a disposable 0700 HOME first.
For the account row sign in there, never copy sign-ins. Discard the test HOME after the run.
"""

import argparse
import json
import os
import pwd
import re
import secrets
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from charmer import util

ROWS = {"gpt-6.3-astra": "astra", "mistral-5-flash": "mistral-flash", "mistral-5-nano": "mistral-nano",
        "deepseek-flash": "deepseek-flash", "muse-ember-1.1": "muse-ember", "meta-max": "probe-ember:max",
        "kimi-for-coding": "kimi-code", "or-gpt": "or-gpt", "or-gemini-read": "or-gemini", "qwen4-max": "qwen-max"}


def arguments(parser):
    parser.add_argument("--home", type=Path, help="disposable candidate HOME")
    parser.add_argument("--key-file", type=Path, help="provider keys, passed by path only")
    parser.add_argument("--approve", nargs="+", choices=ROWS, default=[])


def turn(row, cmd, folder, env):
    nonce = "LIVE-OK " + secrets.token_hex(12)
    tool = row == "or-gemini-read"
    prompt = f"Reply with exactly: {nonce}"
    flags = ["--tools", ""]
    if tool:
        fixture = folder / "fixture.txt"
        fixture.write_text(nonce)
        prompt = f"Use Read exactly once on {fixture}. Reply with exactly its content."
        flags = ["--tools", "Read", "--allowedTools", "Read", "--verbose", "--output-format", "stream-json", "--max-turns", "2"]
    result = subprocess.run([cmd, "direct", ROWS[row], "--", "-p", prompt, *flags], cwd=folder, env=env,
                            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=240)
    if result.returncode:
        first = (result.stderr.strip() or f"candidate exited {result.returncode}").splitlines()[0]
        return "failed: " + re.sub(r"[A-Za-z0-9._~+/=@:-]{20,}", "[redacted]", util.clean(first))[:180]
    reply = result.stdout
    if tool:
        events = [json.loads(line) for line in reply.splitlines() if line.strip()]
        calls = [c for e in events if e["type"] == "assistant" for c in e["message"]["content"] if c["type"] == "tool_use"]
        if len(calls) != 1 or calls[0]["name"] != "Read" or calls[0]["input"]["file_path"] != str(fixture):
            return "failed: expected one Read of the fixture"
        reply = events[-1].get("result", "")
    return "ok" if nonce in reply else "failed: missing nonce"


def checks(args):
    results = dict.fromkeys(ROWS, "not approved")
    if args.approve:
        home = args.home and args.home.resolve()
        personal = (Path.home().resolve(), Path(pwd.getpwuid(os.getuid()).pw_dir).resolve())
        if not home or home in personal or home.stat().st_mode & 0o077 or home.stat().st_uid != os.getuid():
            raise SystemExit("Use --home with a separate, private candidate HOME (mode 0700)")
        if not args.key_file and set(args.approve) - {"gpt-6.3-astra"}:
            raise SystemExit("Key rows need --key-file PATH")
        cmd = home / ".local/bin/charmer"
        if not cmd.resolve(strict=True).is_relative_to(home):
            raise SystemExit("Install the candidate inside the test HOME")
        env = {k: os.environ[k] for k in ("PATH", "SSL_CERT_FILE", "SSL_CERT_DIR") if k in os.environ}
        env.update(HOME=str(home), DISABLE_AUTOUPDATER="1", DISABLE_UPDATES="1")
        path = home / ".config/charmer/charmer.json"
        doc = util.read_json(path, {})
        data = util.read_json(Path(util.__file__).parent / "data/catalog.json")
        providers = {data["models"][ROWS[r]]["provider"] for r in args.approve if r != "meta-max"}
        doc["providers"] = {p: {"disabled": True} for p in data["providers"] if p not in providers}
        doc["models"] = {}
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            doc["settings"] = {"port": sock.getsockname()[1], "auto_refresh": False,
                               "key_file": str(args.key_file.resolve()) if args.key_file else None}
        if "meta-max" in args.approve:
            # The shipped Meta lines exclude max until the endpoint accepts it.
            doc["providers"]["probe-meta"] = data["providers"]["meta"]
            doc["models"]["probe-ember"] = dict(data["models"]["muse-ember"], provider="probe-meta",
                                                  efforts=["max"], default_effort="max")
        util.write_json(path, doc)
        with tempfile.TemporaryDirectory(dir=home) as work:
            env["TMPDIR"] = work
            try:
                for row in dict.fromkeys(args.approve):
                    try:
                        results[row] = turn(row, cmd, Path(work), env)
                    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError, IndexError) as exc:
                        results[row] = f"failed: {type(exc).__name__} during turn"
            finally:
                subprocess.run([cmd, "gateway", "stop"], cwd=work, env=env, capture_output=True, check=True)
    return [f"{row}: {status}" for row, status in results.items()]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    arguments(parser)
    lines = checks(parser.parse_args())
    print(*lines, sep="\n")
    sys.exit(int(any("failed:" in line for line in lines)))
