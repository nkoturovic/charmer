#!/usr/bin/env python3
"""Pin a Claude Code release: verify Anthropic's signed manifest, write the pin file.

  python3 tools/pin_claude.py VERSION [--from DIR]

Fetches https://downloads.claude.ai/claude-code-releases/VERSION/manifest.json and its .sig (or reads them from
DIR/VERSION/), verifies the signature with GnuPG against the vendored release key (tools/claude-release-key.asc,
fingerprint below) in a throwaway keyring, and writes src/charmer/data/catalog/native-contract.json with the size
and sha256 of the four platform builds charmer ships for. Users never need GnuPG; only this tool does.
"""

import hashlib
import json
import re
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KEY = ROOT / "tools" / "claude-release-key.asc"
FINGERPRINT = "31DDDE24DDFAB679F42D7BD2BAA929FF1A7ECACE"
URL = "https://downloads.claude.ai/claude-code-releases/{version}/{name}"
PLATFORMS = ("linux-x64", "linux-arm64", "darwin-x64", "darwin-arm64")
OUT = ROOT / "src" / "charmer" / "data" / "catalog" / "native-contract.json"


def fetch(version, name, source):
    if source:
        return (Path(source) / version / name).read_bytes()
    with urllib.request.urlopen(URL.format(version=version, name=name), timeout=30) as response:
        return response.read(1 << 20)


def verify(manifest, signature):
    with tempfile.TemporaryDirectory(prefix="pin-claude-") as tmp:
        Path(tmp, "m").write_bytes(manifest)
        Path(tmp, "m.sig").write_bytes(signature)
        gpg = ["gpg", "--no-options", "--homedir", tmp, "--batch", "--no-tty", "--no-auto-key-retrieve"]
        env = {"PATH": "/usr/bin:/bin", "HOME": tmp, "GNUPGHOME": tmp}
        subprocess.run([*gpg, "--import", str(KEY)], env=env, capture_output=True, check=True)
        result = subprocess.run([*gpg, "--status-fd", "1", "--verify", f"{tmp}/m.sig", f"{tmp}/m"],
                                env=env, capture_output=True, text=True, check=False)
    valid = [line.split() for line in result.stdout.splitlines() if line.startswith("[GNUPG:] VALIDSIG ")]
    if result.returncode != 0 or not valid or any(row[-1] != FINGERPRINT for row in valid):
        sys.exit("the manifest's signature does not verify with Anthropic's release key")


def main(argv):
    if not argv or not re.fullmatch(r"\d+\.\d+\.\d+", argv[0]):
        sys.exit(__doc__)
    version = argv[0]
    source = argv[argv.index("--from") + 1] if "--from" in argv else None
    manifest, signature = fetch(version, "manifest.json", source), fetch(version, "manifest.json.sig", source)
    verify(manifest, signature)
    doc = json.loads(manifest)
    if doc.get("version") != version:
        sys.exit(f"the manifest names version {doc.get('version')}, not {version}")
    platforms = {}
    for name in PLATFORMS:
        entry = doc["platforms"][name]
        if not re.fullmatch(r"[0-9a-f]{64}", entry["checksum"]) or int(entry["size"]) <= 0:
            sys.exit(f"the manifest's {name} entry is malformed")
        platforms[name] = {"sha256": entry["checksum"], "size": int(entry["size"])}
    pin = {"version": 2, "verified": [{"version": version, "platforms": platforms,
                                        "manifest_sha256": hashlib.sha256(manifest).hexdigest()}]}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(pin, indent=1, sort_keys=True) + "\n")
    print(f"pinned Claude Code {version}: {', '.join(PLATFORMS)} → {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main(sys.argv[1:])
