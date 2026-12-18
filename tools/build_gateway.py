#!/usr/bin/env python3
"""Build the gateway from gateway/recipe.json. Requires Python 3.12+ and Git.

  python3 tools/build_gateway.py --work WORK --out OUT [--targets linux-amd64] [--test]
  python3 tools/build_gateway.py --work WORK --regenerate-modules

Only module resolution and vendoring use the Go proxy. --test runs the patches'
own tests (TestCharmer…) in a loopback-only Linux namespace (requires bubblewrap).
"""

import argparse
import difflib
import hashlib
import json
import os
import platform
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
from pathlib import Path

GATEWAY = Path(__file__).resolve().parents[1] / "gateway"
RECIPE = json.loads((GATEWAY / "recipe.json").read_text())
MODULES = GATEWAY / RECIPE["modules_patch"]
PROXY = {"GOFLAGS": "-mod=mod", "GOPROXY": "https://proxy.golang.org", "GOSUMDB": "sum.golang.org"}


def verify(path, expected):
    with path.open("rb") as f:
        actual = hashlib.file_digest(f, "sha256").hexdigest()
    if actual != expected:
        raise ValueError(f"{path}: SHA256 {actual}, expected {expected}")


def unpack(work, dest, url, sha256):
    archive = work / dest.name / "archive.tar.gz"
    archive.parent.mkdir(exist_ok=True)
    if not archive.exists():
        with tempfile.TemporaryDirectory(dir=archive.parent) as tmp:
            download = Path(tmp) / archive.name
            with urllib.request.urlopen(url, timeout=90) as response, download.open("xb") as out:
                shutil.copyfileobj(response, out)
            verify(download, sha256)
            download.replace(archive)
    else:
        verify(archive, sha256)
    dest.mkdir()
    with tarfile.open(archive, "r:gz") as tar:
        tar.extractall(dest, filter="data")
    root, = dest.iterdir()
    return root


def sources(work, tree):
    machine = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}
    host = platform.system().lower() + "-" + machine[platform.machine().lower()]
    sdk = RECIPE["go"]["archives"][host]
    go = unpack(work, tree / "toolchain", "https://go.dev/dl/" + sdk["file"], sdk["sha256"])
    upstream = RECIPE["upstream"]
    url = f"{upstream['repository']}/archive/{upstream['commit']}.tar.gz"
    src = unpack(work, tree / "gateway", url, upstream["archive_sha256"])
    return src, go


def environment(work, go, src):
    for name in ("home", "tmp", "gocache", "gopath"):
        (work / name).mkdir(exist_ok=True, mode=0o700)
    env = {k: os.environ[k] for k in ("PATH", "SSL_CERT_FILE", "SSL_CERT_DIR") if k in os.environ}
    env.update(PATH=f"{go}/bin:{env['PATH']}", LC_ALL="C", HOME=str(work / "home"), TMPDIR=str(work / "tmp"),
               GOROOT=str(go), GOCACHE=str(work / "gocache"), GOPATH=str(work / "gopath"), CGO_ENABLED="0",
               GOTOOLCHAIN="local", GOFLAGS="-mod=vendor", GOPROXY="off", GOSUMDB="off", GOENV="off",
               GOWORK="off", GOTELEMETRY="off", GIT_CEILING_DIRECTORIES=str(src.parent))
    return env


def regenerate_modules(src, env):
    originals = {name: (src / name).read_text().splitlines(True) for name in ("go.mod", "go.sum")}
    for cmd in (["go", "get", *RECIPE["overrides"]], ["go", "mod", "tidy"]):
        subprocess.run(cmd, cwd=src, env=env | PROXY, check=True)
    patch = []
    for name, old in originals.items():
        new = (src / name).read_text().splitlines(True)
        if old != new:
            patch.append(f"diff --git a/{name} b/{name}\n")
            patch.extend(difflib.unified_diff(old, new, f"a/{name}", f"b/{name}"))
    MODULES.write_text("".join(patch))


def apply(src, env, patch):
    cmd = ["git", "apply", "--whitespace=error"]
    files = subprocess.check_output([*cmd, "--numstat", patch], cwd=src, env=env, text=True)
    names = {line.split("\t")[2] for line in files.splitlines()}
    if patch == MODULES and not names <= {"go.mod", "go.sum"}:
        raise ValueError(f"unexpected files in {patch}: {sorted(names)}")
    check = subprocess.run([*cmd, "--check", "--verbose", patch], cwd=src, env=env, text=True, stderr=subprocess.PIPE)
    if check.returncode or "offset" in check.stderr:
        raise ValueError(f"{patch}: {check.stderr}")
    subprocess.run([*cmd, patch], cwd=src, env=env, check=True)
    return names


def prepare(src, env):
    apply(src, env, MODULES)
    subprocess.run(["go", "mod", "vendor"], cwd=src, env=env | PROXY, check=True)
    packages = set()
    for entry in RECIPE["patches"]:
        patch = GATEWAY / "patches" / entry["file"]
        verify(patch, entry["sha256"])
        for name in apply(src, env, patch):
            packages.add("./" + str(Path(name).parent))
    return sorted(packages)


def compile_target(src, env, out, target):
    goos, goarch = target.split("-")
    binary = out / target / "cli-proxy-api"
    binary.parent.mkdir(exist_ok=True)
    pin = RECIPE["upstream"]
    ldflags = (f"-s -w -buildid= -X main.Version={pin['version']} -X main.Commit={pin['commit']} "
               "-X main.BuildDate=1970-01-01T00:00:00Z")
    cmd = ["go", "build", *RECIPE["flags"], "-ldflags=" + ldflags, "-o", binary, "./cmd/server"]
    subprocess.run(cmd, cwd=src, env=env | {"GOOS": goos, "GOARCH": goarch}, check=True)
    return binary


def linked_modules(src, env, binaries):
    modules = set()
    for binary in binaries:
        info = subprocess.check_output(["go", "version", "-m", binary], cwd=src, env=env, text=True)
        if not info.splitlines()[0].endswith("go" + RECIPE["go"]["version"]):
            raise ValueError(f"unexpected Go version in {binary}")
        for line in info.splitlines():
            if line.startswith("\tdep\t"):
                _, name, version, *_ = line.split()
                modules.add((name, version))
    if not modules:
        raise ValueError("no linked modules found")
    return sorted(modules)


def notices(src, go, modules, path):
    files = [("CLIProxyAPI " + RECIPE["upstream"]["tag"], src / "LICENSE"),
             ("Go " + RECIPE["go"]["version"], go / "LICENSE")]
    for name, version in modules:
        root = src / "vendor" / name
        texts = sorted(p for p in root.iterdir() if p.is_file() and
                       p.name.lower().startswith(("license", "licence", "copying", "copyright", "notice")))
        if not any(p.name.lower().startswith(("license", "licence", "copying")) for p in texts):
            raise ValueError(f"missing licence for {name}")
        files.extend((name + " " + version, text) for text in texts)
    with path.open("wb") as f:
        for title, text in files:
            f.write(f"=== {title} / {text.name} ===\n\n".encode())
            f.write(text.read_bytes())
            f.write(b"\n\n")


def build(work_dir, out_dir, targets, *, test=False):
    work, out = Path(work_dir).resolve(), Path(out_dir).resolve()
    targets = list(targets)
    if not targets or not set(targets) <= set(RECIPE["targets"]):
        raise ValueError(f"expected one or more targets from {RECIPE['targets']}")
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=work) as temp:
        src, go = sources(work, Path(temp))
        env = environment(work, go, src)
        packages = prepare(src, env)
        if test:
            # Upstream's own suites stay upstream's: some of their timing and race tests fail at random.
            cmd = ["bwrap", "--unshare-net", "--dev-bind", "/", "/", "--die-with-parent", "go", "test", "-count=1",
                   "-run", "^TestCharmer"]
            subprocess.run([*cmd, *packages], cwd=src, env=env, check=True)
        binaries = {t: compile_target(src, env, out, t) for t in targets}
        models = out / "gateway-models.json"
        shutil.copyfile(src / "internal/registry/models/models.json", models)
        notices(src, go, linked_modules(src, env, binaries.values()), out / "NOTICES")
        return {"binaries": binaries, "models": models, "notices": out / "NOTICES"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--targets", nargs="+", choices=RECIPE["targets"], default=RECIPE["targets"])
    parser.add_argument("--test", action="store_true")
    parser.add_argument("--regenerate-modules", action="store_true")
    args = parser.parse_args()
    if args.regenerate_modules:
        work = args.work.resolve()
        work.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=work) as temp:
            src, go = sources(work, Path(temp))
            regenerate_modules(src, environment(work, go, src))
    elif args.out is None:
        parser.error("--out is required for a build")
    else:
        result = build(args.work, args.out, args.targets, test=args.test)
        print(json.dumps(result, default=str, indent=2))


if __name__ == "__main__":
    main()
