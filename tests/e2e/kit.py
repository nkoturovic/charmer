"""Stage just the local candidate checks' inputs; no download or signing key enters the sandbox."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import build


def second_release(a, kit):
    # release.py has already built and signed A. Reuse its runtime and gateway offline.
    key = a.parent / "test-key"
    trust = a.parent / "allowed_signers"
    sums = (a / "SHA256SUMS").read_bytes()
    subprocess.run(["ssh-keygen", "-Y", "verify", "-f", trust, "-I", "release@charmer", "-n", "charmer-release",
                    "-s", a / "SHA256SUMS.sshsig"], input=sums, check=True)
    hashes = {name: sha for sha, name in (line.split() for line in sums.decode().splitlines())}
    archive, = a.glob("charmer-*.tar.gz")
    for file in (archive, a / "MANIFEST.json"):
        if build.sha256(file) != hashes[file.name]:
            sys.exit(f"Wrong checksum: {file.name}")
    doc = json.loads((a / "MANIFEST.json").read_bytes())
    if not doc["test_build"]:
        sys.exit("Expected a test-key release; use --genuine for production")
    asset = doc.pop("assets")[archive.name]
    major, _, patch = doc["version"].rpartition(".")
    doc["version"] = f"{major}.{int(patch) + 1}"
    b = kit / "B"
    b.mkdir()
    shutil.copyfile(trust, kit / "allowed_signers")
    with tempfile.TemporaryDirectory() as work:
        with tarfile.open(archive) as tar:
            tar.extractall(work, filter="data")
        root = Path(work) / f"charmer-{doc['version']}-{asset['target']}"
        (Path(work) / archive.name.removesuffix(".tar.gz")).rename(root)
        shutil.copy(root / "libexec/charmer/cli-proxy-api", kit / "cli-proxy-api")
        build.manifest(root, dict(json.loads((root / "MANIFEST.json").read_bytes()), version=doc["version"]))
        package, = root.glob("lib/python*/site-packages/charmer")
        (package / "__init__.py").write_text(f"__version__ = {doc['version']!r}\n")
        for cached in (package / "__pycache__").glob("__init__.*.pyc"):
            cached.unlink()
        dest = b / (root.name + ".tar.gz")
        asset.update(build.archive(root, dest, 0, sys.executable))
    build.write_release(b, doc, {dest.name: asset}, trust)
    subprocess.run(["ssh-keygen", "-Y", "sign", "-f", key, "-n", "charmer-release", b / "SHA256SUMS"], check=True)
    (b / "SHA256SUMS.sig").rename(b / "SHA256SUMS.sshsig")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kit", type=Path)
    for option in ("dist", "claude", "previous"):
        parser.add_argument("--" + option, type=Path, required=True)
    parser.add_argument("--genuine", action="store_true")
    args = parser.parse_args()
    kit = args.kit
    old = args.previous
    previous = Path(os.environ.get("CHARMER_TEST_PREVIOUS_CLAUDE", old / "claude-2.1.326"))
    if not previous.is_file():
        sys.exit("Supply the 2.6.1 client as --previous DIR/claude-2.1.326 or set CHARMER_TEST_PREVIOUS_CLAUDE")
    shutil.copyfile(previous, kit / "claude-2.1.326")
    shutil.copy(args.claude, kit / "claude")
    (kit / "legacy").mkdir()
    for name in ("install.sh", "MANIFEST.json", "SHA256SUMS", "SHA256SUMS.sshsig", "charmer-2.6.1-linux-x86_64.tar.gz"):
        shutil.copyfile(old / name, kit / "legacy" / name)
    shutil.copytree(args.dist, kit / "A")
    if args.genuine:
        (kit / "genuine").touch()
    else:
        second_release(args.dist, kit)


if __name__ == "__main__":
    main()
