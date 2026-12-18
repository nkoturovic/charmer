#!/usr/bin/env python3
"""Build the unsigned release folder. Sign SHA256SUMS separately."""

import argparse
import datetime
import hashlib
import json
import os
import posixpath
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
PACKAGING = ROOT / "packaging"
RUNTIME = json.loads((PACKAGING / "targets.json").read_text())
TARGETS = RUNTIME["targets"]
LIB = "lib/python" + RUNTIME["python"].rsplit(".", 1)[0]
SITE = LIB + "/site-packages"
PBS = "https://github.com/astral-sh/python-build-standalone/releases/download"
TRUST = "data/release-trust/allowed_signers"

sys.path.insert(0, str(ROOT / "src"))
from charmer import __version__, claude, net


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def manifest(folder, document):
    (folder / "MANIFEST.json").write_text(json.dumps(document, indent=2, sort_keys=True) + "\n")


def extract(archive, folder):
    folder.mkdir(parents=True)
    with tarfile.open(archive, "r:gz") as tar:
        for member in tar:
            name = member.name
            if name != posixpath.normpath(name) or name.split("/")[0] != "python":
                raise ValueError(f"Unexpected runtime path: {name}")
            if member.issym():
                link = posixpath.normpath(posixpath.join(posixpath.dirname(name), member.linkname))
                if not link.startswith("python/"):
                    raise ValueError(f"Runtime link escapes python/: {name}")
            elif not (member.isfile() or member.isdir()):
                raise ValueError(f"Unsupported runtime entry: {name}")
        tar.extractall(folder, filter="data")


def prune(runtime):
    # The _dbm extension links Berkeley DB. Keep curses and its terminfo database.
    patterns = ["include", "bin/idle*", "bin/pip*", "bin/pydoc*", "bin/*-config", "share/man",
                "lib/pkgconfig", "lib/itcl*", "lib/libtcl*", "lib/libtk*", "lib/tcl*", "lib/tk*", "lib/thread*"]
    patterns.extend(f"{LIB}/{name}" for name in [
        "idlelib", "tkinter", "turtledemo", "test", "_test*", "ensurepip", "lib2to3", "dbm/ndbm.py",
        "lib-dynload/_dbm*", "lib-dynload/_tkinter*", "lib-dynload/_test*", "site-packages/pip*",
    ])
    for pattern in patterns:
        for path in runtime.glob(pattern):
            if path.is_symlink() or path.is_file():
                path.unlink()
            else:
                shutil.rmtree(path)
    for path in runtime.rglob("*"):
        if path.is_symlink() and not path.resolve(strict=True).is_relative_to(runtime.resolve()):
            raise ValueError(f"Runtime link points outside the bundle: {path}")


def runtime_for(work, target):
    print(f"Preparing CPython {RUNTIME['python']} for {target}", flush=True)
    record = TARGETS[target]
    download = work / target / "download"
    download.mkdir(parents=True)
    archive = download / record["filename"]
    url = f"{PBS}/{RUNTIME['release']}/{quote(archive.name)}"
    net.download(url, archive, record["size"], record["sha256"])
    folder = download.parent / "runtime"
    extract(archive, folder)
    runtime = folder / "python"
    prune(runtime)
    return runtime


def package_for(work, python, epoch, trust):
    site = work / "site"
    package = site / "charmer"
    shutil.copytree(ROOT / "src/charmer", package, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    if trust:
        shutil.copyfile(trust, package / TRUST)
    subprocess.run([python, "-I", "-B", "-m", "compileall", "-q", "-f", "--invalidation-mode", "unchecked-hash",
                    "-d", SITE, site], check=True, env={**os.environ, "SOURCE_DATE_EPOCH": str(epoch)})
    return site


def gateway_for(work, targets, directory):
    go = [TARGETS[target]["gateway"] for target in targets]
    if directory:
        return {"binaries": {name: directory / f"cli-proxy-api-{name}" for name in go},
                "models": directory / "gateway-models.json", "notices": directory / "NOTICES"}
    sys.path.insert(0, str(ROOT / "tools"))
    import build_gateway
    return build_gateway.build(work / "gateway", work / "gateway-dist", go)


def stage(root, target, runtime, site, gateway, common):
    shutil.copytree(runtime, root / "runtime/python", symlinks=True)
    shutil.copytree(site, root / SITE)
    # Only a relative path, never executable startup code. Works under -I, even after relocation.
    internal = root / "runtime/python" / SITE
    internal.mkdir(exist_ok=True)
    (internal / "charmer.pth").write_text(os.path.relpath(root / SITE, internal) + "\n")
    (root / "bin").mkdir()
    for name in ("charmer", "charmer-proxy"):
        launcher = root / "bin" / name
        shutil.copyfile(PACKAGING / f"launcher-{name}.sh", launcher)
        launcher.chmod(0o755)
    binary = root / "libexec/charmer/cli-proxy-api"
    binary.parent.mkdir(parents=True)
    shutil.copyfile(gateway["binaries"][TARGETS[target]["gateway"]], binary)
    binary.chmod(0o755)
    share = root / "share/charmer"
    share.mkdir(parents=True)
    shutil.copyfile(gateway["models"], share / "gateway-models.json")
    shutil.copyfile(gateway["notices"], share / "NOTICES")
    if (ROOT / "docs").is_dir():
        shutil.copytree(ROOT / "docs", share / "docs")
    shutil.copyfile(ROOT / "README.md", share / "README.md")
    licenses = root / "share/licenses"
    shutil.copytree(PACKAGING / "licenses", licenses / "python")
    shutil.copyfile(ROOT / "LICENSE", licenses / "LICENSE")
    digest = sha256(binary)
    manifest(root, {**common, "target": target, "gateway": {"sha256": digest}})
    return digest


# Use the same pinned zlib on every build host.
COMPRESS = """
import gzip, shutil, sys
with gzip.GzipFile(filename='', fileobj=sys.stdout.buffer, mode='wb', compresslevel=9, mtime=0) as out:
    shutil.copyfileobj(sys.stdin.buffer, out, 1 << 20)
"""


def archive(root, output, epoch, python):
    def normalize(info):
        if not (info.isfile() or info.isdir() or info.issym()):
            raise ValueError(f"Unexpected bundle entry: {info.name}")
        info.uid = info.gid = 0
        info.uname = info.gname = ""
        info.mtime = epoch
        info.mode = 0o755 if info.mode & 0o111 else 0o644
        return info

    raw = root.with_name(root.name + ".tar")
    with tarfile.open(raw, "w", format=tarfile.PAX_FORMAT) as tar:
        for path in [root, *sorted(root.rglob("*"), key=str)]:
            tar.add(path, arcname=path.relative_to(root.parent), recursive=False, filter=normalize)
    with raw.open("rb") as source, output.open("wb") as dest:
        subprocess.run([python, "-I", "-B", "-c", COMPRESS], stdin=source, stdout=dest, check=True)
    return {"size": output.stat().st_size, "sha256": sha256(output), "tar_sha256": sha256(raw)}


def sums(hashes):
    return "".join(f"{hashes[name]}  {name}\n" for name in sorted(hashes))


def write_release(out, common, assets, signers):
    manifest(out, {**common, "assets": assets})
    hashes = {name: asset["sha256"] for name, asset in assets.items()}
    signer, = [line for line in signers.read_text().splitlines() if line.startswith("release@charmer ")]
    script = (PACKAGING / "install.sh").read_text()
    for key, value in (("VERSION", common["version"]), ("SIGNER", signer), ("CHECKSUMS", sums(hashes).rstrip())):
        script = script.replace(f"'@{key}@'", shlex.quote(value))
    (out / "install.sh").write_text(script)
    (out / "install.sh").chmod(0o755)
    for name in ("MANIFEST.json", "install.sh"):
        hashes[name] = sha256(out / name)
    (out / "SHA256SUMS").write_text(sums(hashes))


def release(args, work):
    epoch = args.source_date_epoch
    if epoch is None:
        epoch = int(subprocess.check_output(["git", "-C", ROOT, "log", "-1", "--format=%ct"]))
    args.out.mkdir(parents=True, exist_ok=True)
    if any(args.out.iterdir()):
        sys.exit(f"Choose an empty output folder: {args.out}")
    client = json.loads(claude.CONTRACT.read_text())["verified"][0]
    for target in args.targets:
        if TARGETS[target]["claude_code"] not in client["platforms"]:
            sys.exit(f"No Claude Code pin for {target}")
    common = {"format": 1, "name": "charmer", "version": __version__, "state_format": 4,
              "release_date": datetime.datetime.fromtimestamp(epoch, datetime.UTC).date().isoformat(),
              "claude_code": {"version": client["version"], "platforms": client["platforms"]},
              "test_build": args.trust is not None}
    gateway = gateway_for(work, args.targets, args.gateway_dist)
    host = next(name for name, record in TARGETS.items() if record["claude_code"] == claude.host())
    host_runtime = runtime_for(work, host)
    python = host_runtime / "bin/python3"
    subprocess.run([python, "-I", "-B", "-c", "import curses, ssl, sqlite3, json, tarfile, hashlib"], check=True)
    site = package_for(work, python, epoch, args.trust)
    assets = {}
    for target in args.targets:
        runtime = host_runtime if target == host else runtime_for(work, target)
        root = work / target / f"charmer-{__version__}-{target}"
        gateway_hash = stage(root, target, runtime, site, gateway, common)
        if target == host:
            subprocess.run([root / "runtime/python/bin/python3", "-I", "-B", "-c", "import charmer"], check=True)
        dest = args.out / (root.name + ".tar.gz")
        asset = archive(root, dest, epoch, python)
        assets[dest.name] = {"target": target, "gateway_sha256": gateway_hash, **asset}
        print(dest.name, asset["sha256"], flush=True)
    write_release(args.out, common, assets, site / "charmer" / TRUST)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["release"])
    parser.add_argument("--out", type=Path, default=Path("dist"))
    parser.add_argument("--targets", nargs="+", choices=TARGETS, default=list(TARGETS))
    parser.add_argument("--trust", type=Path, help="test build only: replace allowed_signers")
    parser.add_argument("--source-date-epoch", type=int)
    parser.add_argument("--gateway-dist", type=Path,
                        help="folder with cli-proxy-api-GOOS-GOARCH, gateway-models.json and NOTICES")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="charmer-build-") as work:
        release(args, Path(work))


if __name__ == "__main__":
    main()
