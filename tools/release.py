#!/usr/bin/env python3
"""Release charmer one step at a time. Run from the release checkout, with origin set to the public repository."""

import argparse
import base64
import datetime
import gzip
import hashlib
import io
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import build, live
from charmer import __version__ as VERSION, claude, net, update, util

TAG = f"v{VERSION}"
RC = f"rc/{VERSION}"
TITLE = f"charmer {VERSION}"
BASE = "v2.6.1"
DATA = ROOT / "src/charmer/data"
TARGETS = {"linux-x86_64", "linux-aarch64", "darwin-arm64", "darwin-x86_64"}
BUNDLES = {f"charmer-{VERSION}-{target}.tar.gz": target for target in TARGETS}
SUMS = "SHA256SUMS"
SIGNATURE = SUMS + ".sshsig"


def require(ok, reason):
    if not ok:
        raise util.CharmerError(reason)


def run(*cmd, **kwargs):
    return subprocess.run(cmd, cwd=ROOT, check=True, **kwargs)


def output(*cmd):
    return run(*cmd, stdout=subprocess.PIPE, text=True).stdout.strip()


def head():
    return output("git", "rev-parse", "HEAD")


def date():
    epoch = int(output("git", "log", "-1", "--format=%ct"))
    return datetime.datetime.fromtimestamp(epoch, datetime.UTC).date().isoformat()


def notes(text, day):
    sections = re.split(r"(?m)(?=^## )", text)
    matches = [s for s in sections if s.startswith(f"## [{VERSION}]")]
    require(len(matches) == 1 and matches[0].splitlines()[0] == f"## [{VERSION}] — {day}",
            f"Expected one CHANGELOG.md heading: ## [{VERSION}] — {day}")
    return matches[0].strip() + "\n"


def check_docs(root):
    pages = list((root / "docs").rglob("*.md"))
    require(pages, "Missing docs pages")
    for page in [*pages, *root.glob("*.md")]:
        text = page.read_text()
        require(not re.search(r"\b(TODO|FIXME|TBD|XXX|UNRELEASED)\b|<!--\s*DRAFT", text, re.I),
                f"Drafting marker in {page}")
        if page not in pages:
            continue
        text = re.sub(r"(?ms)^```.*?^```|`[^`\n]*`", "", text)
        for link in re.findall(r"(?m)(?:\]\(\s*|^\s*\[[^\]]+\]:\s*)<?([^\s)>]+)", text):
            url = urlsplit(link)
            if url.scheme or url.netloc:
                continue
            dest = (page.parent / unquote(url.path)).resolve() if url.path else page
            require(dest.is_relative_to(root) and dest.exists(), f"Broken link in {page}: {link}")
            if url.fragment and dest.suffix == ".md":
                target = dest.read_text()
                headings = re.findall(r"(?m)^#{1,6}\s+(.+)$", target)
                anchors = {re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-") for h in headings}
                anchors.update(re.findall(r'''(?:id|name)=["']([^"']+)["']''', target))
                require(unquote(url.fragment) in anchors, f"Broken anchor in {page}: {link}")


def check():
    require(output("git", "branch", "--show-current") == "main" and not output("git", "status", "--porcelain"),
            "Use a clean checkout on main")
    require(re.fullmatch(update.VERSION, VERSION), "Expected a version like 3.0.0")
    tags = output("git", "ls-remote", "--refs", "--tags", "origin")
    versions = re.findall(rf"(?m)refs/tags/v({update.VERSION})$", tags)
    require(versions and all(update._newer(VERSION, v) for v in versions), "Not newer than the public tags")
    notes((ROOT / "CHANGELOG.md").read_text(), date())
    check_docs(ROOT)
    run(sys.executable, "tools/leakscan.py", "--tree")
    run(sys.executable, "tools/leakscan.py", "--range", f"{BASE}..HEAD")


def compare(local, other):
    require(local.stat().st_size == other.stat().st_size and build.sha256(local) == build.sha256(other),
            f"{local.name} differs in size or SHA256")


def ci(dist):
    sha = head()
    run("git", "push", "--no-follow-tags", "origin", f"{sha}:refs/heads/{RC}")
    query = ["gh", "run", "list", "--workflow", "release.yml", "--commit", sha, "--event", "workflow_dispatch",
             "--json", "databaseId", "--jq", ".[].databaseId"]
    before = set(output(*query).split())
    # A dispatch takes a branch, not a commit; the workflow itself checks that the branch head is this commit.
    run("gh", "workflow", "run", "release.yml", "--ref", RC, "-f", f"ref={sha}")
    for _ in range(30):
        ids = set(output(*query).split()) - before
        if ids:
            break
        time.sleep(3)
    require(len(ids) == 1, f"Expected one new release.yml run for {sha}")
    job = ids.pop()
    run("gh", "run", "watch", job, "--exit-status")
    with tempfile.TemporaryDirectory() as temp:
        run("gh", "run", "download", job, "--name", "dist", "--dir", temp)
        compare(dist / SUMS, Path(temp) / SUMS)
    print(f"CI #{job} and local {SUMS} agree")


def with_key(*cmd):
    # Do not echo argv or a diagnostic containing the private key path.
    result = subprocess.run(cmd, cwd=ROOT, capture_output=True)
    require(not result.returncode, f"{cmd[0]} signing failed; check the key and destination")


def sign(path, key, namespace="charmer-release"):
    sig = Path(str(path) + ".sshsig")
    require(not sig.exists() and not Path(str(path) + ".sig").exists(), "Signature already exists")
    with_key("ssh-keygen", "-Y", "sign", "-f", key, "-n", namespace, path)
    Path(str(path) + ".sig").rename(sig)
    return sig


def release_files(dist):
    files = {p.name: p for p in dist.iterdir()}
    listed = {*BUNDLES, "MANIFEST.json", "install.sh"}
    require(files.keys() == listed | {SUMS, SIGNATURE} and all(p.is_file() and not p.is_symlink() for p in files.values()),
            "Expected exactly the eight release files")
    raw = files[SUMS].read_bytes()
    update.verify_signature(raw, files[SIGNATURE])
    # OpenSSH accepts sha256 too, but the 2.x verifier requires sha512.
    envelope = io.BytesIO(base64.b64decode(b"".join(files[SIGNATURE].read_bytes().splitlines()[1:-1])))
    envelope.seek(10)  # SSHSIG and version
    fields = [envelope.read(int.from_bytes(envelope.read(4), "big")) for _ in range(4)]
    require(fields[0].startswith(b"\0\0\0\x0bssh-ed25519") and fields[3] == b"sha512", "Expected Ed25519 and SHA512")
    hashes = {name: build.sha256(files[name]) for name in listed}
    require(raw == build.sums(hashes).encode(), "Signed checksums do not match the six release files")
    doc = json.loads(files["MANIFEST.json"].read_bytes())
    require(doc["test_build"] is False and doc["version"] == VERSION, "Wrong version or test build")
    check_manifest(doc, hashes, date())
    return files, doc


def check_manifest(doc, hashes, day):
    require(doc["format"] == 1 and doc["name"] == "charmer" and doc["state_format"] == 4
            and doc["version"] == VERSION and re.fullmatch(update.VERSION, VERSION) and update._newer(VERSION, BASE[1:])
            and doc["release_date"] == day and doc["test_build"] is False, "Incompatible release manifest")
    client = doc["claude_code"]
    require(re.fullmatch(update.VERSION, client["version"]) and client["platforms"].keys() ==
            {"linux-x64", "linux-arm64", "darwin-x64", "darwin-arm64"}, "Invalid Claude Code pin")
    for pin in client["platforms"].values():
        require(type(pin["size"]) is int and pin["size"] > 0 and re.fullmatch("[a-f0-9]{64}", pin["sha256"]),
                "Invalid Claude Code size or digest")
    require(doc["assets"].keys() == BUNDLES.keys(), "Expected all four bundles")
    for name, target in BUNDLES.items():
        asset = doc["assets"][name]
        require(asset["target"] == target and asset["sha256"] == hashes[name], f"Incorrect asset: {name}")


def check_bundle(path, doc, folder):
    asset = doc["assets"][path.name]
    top = path.name.removesuffix(".tar.gz")
    with gzip.open(path) as stream:
        require(path.stat().st_size == asset["size"] and hashlib.file_digest(stream, "sha256").hexdigest()
                == asset["tar_sha256"], f"Incorrect size or tar digest: {path.name}")
    with tarfile.open(path, "r:gz") as tar:
        for member in tar:
            name = member.name
            link = posixpath.normpath(posixpath.join(posixpath.dirname(name), member.linkname)) if member.issym() else name
            require(name.split("/")[0] == top and name == posixpath.normpath(name) and link.split("/")[0] == top
                    and (member.isfile() or member.isdir() or member.issym()), f"Invalid bundle member: {name}")
        tar.extractall(folder, filter="data")
    root = folder / top
    inner = json.loads((root / "MANIFEST.json").read_bytes())
    fields = ("name", "format", "version", "release_date", "state_format", "claude_code", "test_build")
    require(all(inner[k] == doc[k] for k in fields) and inner["target"] == asset["target"] and
            inner["gateway"]["sha256"] == asset["gateway_sha256"] == build.sha256(root / "libexec/charmer/cli-proxy-api"),
            f"Inner manifest or gateway differs: {top}")
    package = root / build.SITE / "charmer"
    compare(update.SIGNERS, package / build.TRUST)
    pin = package / "data/catalog/native-contract.json"
    compare(claude.CONTRACT, pin)
    contract = json.loads(pin.read_bytes())
    latest = max(contract["verified"], key=lambda p: tuple(map(int, p["version"].split("."))))
    require(contract["version"] == 2 and all(latest[k] == doc["claude_code"][k] for k in ("version", "platforms")),
            f"Claude Code pin differs: {top}")
    python = root / "runtime/python/bin/python3"
    require(python.is_file() and os.access(python, os.X_OK), f"Missing executable runtime: {top}")
    if build.TARGETS[asset["target"]]["claude_code"] == claude.host():
        require(output(python, "-I", "-c", "print('ok')") == "ok", f"Runtime check failed: {top}")
    else:
        print(f"{top}: runtime execution requires the matching CI runner")


def verify(dist):
    files, doc = release_files(dist)
    for name in BUNDLES:
        with tempfile.TemporaryDirectory() as temp:
            check_bundle(files[name], doc, Path(temp))
    print("Verified signed assets. Check actual client acquisition in rehearse and latest status in public-check.")


def record(work, message):
    print(message, flush=True)
    report = work / "reports/rc.md"
    report.parent.mkdir(parents=True, exist_ok=True)
    with report.open("a") as file:
        file.write(f"- {util.now()} {message}\n")


def candidate(args, temp):
    genuine = args.command == "rehearse"
    dist = args.dist.resolve()
    if genuine:
        verify(dist)
    else:
        require(shutil.disk_usage(temp).free >= 20 * 2**30, "Free 20 GiB before the local checks")
        run(sys.executable, "tools/test.py")
        record(args.work, f"{head()} unit suite passed")
        gateway = temp / "gateway"
        run(sys.executable, "tools/build_gateway.py", "--work", temp / "go", "--out", gateway, "--test")
        assets = json.loads((dist / "MANIFEST.json").read_bytes())["assets"]
        for name, target in BUNDLES.items():
            go = build.TARGETS[target]["gateway"]
            binary = gateway / go / "cli-proxy-api"
            require(build.sha256(binary) == assets[name]["gateway_sha256"], f"Gateway differs: {name}")
            run("govulncheck", "-mode", "binary", binary)
            binary.rename(gateway / f"cli-proxy-api-{go}")
        record(args.work, "Go patch tests and govulncheck on four matching binaries passed")
        key = temp / "test-key"
        run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key)
        trust = temp / "allowed_signers"
        trust.write_text('release@charmer namespaces="charmer-release,charmer-catalog" ' + key.with_suffix(".pub").read_text())
        dist = temp / "test-dist"
        host = next(t for t in TARGETS if build.TARGETS[t]["claude_code"] == claude.host())
        run(sys.executable, "tools/build.py", "release", "--out", dist, "--trust", trust, "--targets", host,
            "--gateway-dist", gateway)
        sign(dist / SUMS, key)
    run("bash", "tests/e2e/run.sh", "--dist", dist, "--claude", args.claude.resolve(), "--previous", args.previous.resolve(),
        *(["--genuine"] if genuine else []))
    if genuine:
        record(args.work, "Genuine 2.6.1 update and rollback passed")
        results = live.checks(args)
        for line in results:
            record(args.work, line)
        require(not any("failed:" in line for line in results), "Live check failed")
    else:
        record(args.work, "Journeys 1–16, client contract and gateway checks passed with test trust")


def verify_tag(*, pushed=True):
    # Git uses the 'git' namespace. Authorize just the packaged public key for this one verification.
    signer, = [s for s in update.SIGNERS.read_text().splitlines() if s.startswith("release@charmer ")]
    with tempfile.NamedTemporaryFile(mode="w") as allowed:
        allowed.write(re.sub('namespaces="[^"]+"', 'namespaces="git"', signer) + "\n")
        allowed.flush()
        run("git", "-c", f"gpg.ssh.allowedSignersFile={allowed.name}", "tag", "-v", TAG)
    require(output("git", "rev-list", "-1", TAG) == head(), "Release tag does not point at HEAD")
    if pushed:
        remote = output("git", "ls-remote", "origin", f"refs/tags/{TAG}").split()
        require(remote and remote[0] == output("git", "rev-parse", TAG), "The published tag differs")


def tag(key):
    check()
    with_key("git", "-c", "gpg.format=ssh", "-c", f"user.signingkey={key}", "tag", "-s", TAG, "-m", TITLE, head())
    verify_tag(pushed=False)
    run("git", "push", "--atomic", "--no-follow-tags", "origin", "refs/heads/main", f"refs/tags/{TAG}")


def latest():
    require(output("gh", "release", "view", "--json", "tagName", "--jq", ".tagName") == TAG,
            f"{TAG} is not the latest public release")
    verify_tag()


def compare_assets(files, public=False):
    meta = json.loads(output("gh", "release", "view", TAG, "--json", "isDraft,isPrerelease,assets"))
    sizes = {a["name"]: a["size"] for a in meta["assets"]}
    require(meta["isDraft"] is (not public) and meta["isPrerelease"] is False and
            len(meta["assets"]) == len(files) and sizes == {n: p.stat().st_size for n, p in files.items()},
            "Unexpected release status, asset names or sizes")
    with tempfile.TemporaryDirectory() as temp:
        if public:
            latest()
            for name, path in files.items():
                net.download(f"{update.RELEASES}/download/{TAG}/{name}", Path(temp) / name, sizes[name], build.sha256(path))
        else:
            run("gh", "release", "download", TAG, "--dir", temp)
            for name, path in files.items():
                compare(path, Path(temp) / name)
    print("All eight downloaded files match:", "public" if public else "draft")


def confirm(plan):
    print(plan + " [y/N] ", end="", flush=True)
    require(sys.stdin.readline().strip().lower() in ("y", "yes"), "Cancelled")


def promote(dist, draft):
    verify_tag()
    files, _ = release_files(dist)
    if draft:
        text = notes((ROOT / "CHANGELOG.md").read_text(), date())
        # A release page resolves relative links against itself, not the repository.
        text = re.sub(r"\]\((?![a-z]+:|#)", f"]({update.RELEASES.removesuffix('/releases')}/blob/{TAG}/", text)
        run("gh", "release", "create", TAG, "--draft", "--verify-tag", "--title", TITLE, "--notes-file", "-",
            *files.values(), input=text, text=True)
    else:
        confirm(f"Publish {TITLE} ({TAG}, {head()}) with eight signed release files as latest at {update.RELEASES}?")
    compare_assets(files)
    if not draft:
        run("gh", "release", "edit", TAG, "--draft=false", "--latest")
        compare_assets(files, public=True)


PUBLIC = '''set -eu
exec 3>&1 >&2
HOME=$(mktemp -d)
export HOME PATH="$HOME/.local/bin:$PATH" DISABLE_AUTOUPDATER=1 DISABLE_UPDATES=1
work=$(mktemp -d)
curl --proto '=https' -fsSL "$1/install.sh" -o "$work/install.sh"
if [ "$2" = update ]; then
    sh "$work/install.sh" --no-setup --no-modify-path --yes
    charmer --version | grep -Fw 'charmer 2.6.1'
    charmer update --yes
else
    sh "$work/install.sh" --no-modify-path
fi
charmer --version | grep -Fw "charmer $3"
status=0
charmer doctor --json >&3 || status=$?
test "$status" = 1
'''


def public_check(image):
    latest()
    for mode, source in (("fresh", "latest/download"), ("update", f"download/{BASE}")):
        result = output("podman", "run", "--rm", "--entrypoint", "sh", image, "-c", PUBLIC, "sh",
                        f"{update.RELEASES}/{source}", mode, VERSION)
        print(util.clean(result))
        doc = json.loads(result)
        blocked = {c["id"] for c in doc["checks"] if c["level"] == "block"}
        # The 2.6.1 updater already fetched Claude Code; a fresh install has not.
        expected = {"providers", "claude"} if mode == "fresh" else {"providers"}
        require(doc["status"] == "blocked" and blocked == expected, f"Unexpected {mode} doctor checks: {blocked}")


def counts(ref):
    areas = dict.fromkeys(("Product source", "Data", "Patches", "Go product additions", "Go test additions",
                           "Module file additions", "Tests", "Tools", "CI", "Docs"), 0)
    modules = {}
    with subprocess.Popen(["git", "archive", ref], cwd=ROOT, stdout=subprocess.PIPE) as proc:
        with tarfile.open(fileobj=proc.stdout, mode="r|") as archive:
            for member in archive:
                if not member.isfile():
                    continue
                name = member.name
                content = archive.extractfile(member).read()
                lines = content.count(b"\n")
                if (name.startswith("src/charmer/") and name.endswith(".py")) or name in (
                        "packaging/install.sh", "packaging/install.ps1", "packaging/launcher-charmer.sh",
                        "packaging/launcher-charmer-proxy.sh"):
                    modules[name] = lines
                    areas["Product source"] += lines
                elif name.startswith("gateway/") and name.endswith(".patch"):
                    areas["Patches"] += lines
                    for part in content.split(b"\n+++ ")[1:]:
                        path, _, diff = part.partition(b"\n")
                        if path.endswith((b"/go.mod", b"/go.sum")):
                            areas["Module file additions"] += diff.count(b"\n+")
                        elif path.endswith(b".go"):
                            area = "Go test additions" if path.endswith(b"_test.go") else "Go product additions"
                            areas[area] += diff.count(b"\n+")
                elif name.startswith("docs/") or ("/" not in name and name.endswith(".md")):
                    areas["Docs"] += lines
                else:
                    for prefix, area in (("src/charmer/data/", "Data"), ("tests/", "Tests"), ("tools/", "Tools"), (".github/", "CI")):
                        if name.startswith(prefix):
                            areas[area] += lines
        require(proc.wait() == 0, f"Cannot count {ref}")
    return areas, modules


def finish(work):
    latest()
    old, previous = counts(BASE)
    areas, modules = counts(TAG)
    report = [f"# {TITLE} — {head()}\n", f"{update.RELEASES}/tag/{TAG}\n", f"Area (physical lines) | 2.6.1 | {VERSION}",
              "---|---:|---:"]
    report.extend(f"{area} | {old[area]:,} | {n:,}" for area, n in areas.items())
    report.extend(f"`{name}` | {previous.get(name, '—')} | {n}" for name, n in sorted(modules.items()))
    work.mkdir(parents=True, exist_ok=True)
    run("git", "push", "--no-follow-tags", "origin", "--delete", RC)
    (work / "COMPLETION-REPORT.md").write_text("\n".join(report) + "\n")


def catalog(key, temp):
    source = DATA / "catalog.json"
    run(sys.executable, "-I", "-c", "import sys; sys.path.insert(0, 'src'); from charmer import catalog; catalog.load()",
        env={**os.environ, "HOME": str(temp)})
    doc = json.loads(source.read_bytes())
    repo = temp / "catalog"
    remote = output("git", "remote", "get-url", "origin")
    run("git", "init", "-b", "catalog", repo)
    if output("git", "ls-remote", "--heads", "origin", "refs/heads/catalog"):
        # Keep the previous commit as parent but start with an empty index and no checked-out files.
        run("git", "-C", repo, "fetch", "--no-tags", remote, "refs/heads/catalog")
        run("git", "-C", repo, "update-ref", "HEAD", "FETCH_HEAD")
        previous = json.loads(output("git", "-C", repo, "show", "HEAD:catalog.json"))
        doc["serial"] = max(doc["serial"], previous["serial"])
    doc["serial"] += 1
    doc["for"] = [VERSION.rsplit(".", 1)[0]]
    path = repo / source.name
    path.write_text(util.dump_json(doc))
    sig = sign(path, key, "charmer-catalog")
    update.verify_signature(path.read_bytes(), sig, namespace="charmer-catalog")
    confirm(f"Publish catalog {doc['serial']} for charmer {doc['for'][0]} on origin/catalog?")
    run("git", "-C", repo, "add", "--", path.name, sig.name)
    run("git", "-C", repo, "commit", "-m", f"feat: publish catalog {doc['serial']}")
    run("git", "-C", repo, "push", "--no-follow-tags", remote, "refs/heads/catalog")
    source.write_text(re.sub(r'("serial"\s*:\s*)\d+', rf'\g<1>{doc["serial"]}', source.read_text(), count=1))
    print("Commit the updated src/charmer/data/catalog.json to main for the next release.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "build", "ci", "local", "sign", "verify", "rehearse", "tag", "draft", "publish",
                 "public-check", "finish", "catalog"):
        cmd = commands.add_parser(name)
        if name == "build":
            cmd.add_argument("--out", type=Path, default=Path("dist"))
        if name in ("ci", "local", "sign", "verify", "rehearse", "draft", "publish"):
            cmd.add_argument("dist", type=Path, nargs="?", default=Path("dist"))
        if name in ("local", "rehearse", "finish"):
            cmd.add_argument("--work", type=Path, required=True, help="release report directory")
        if name in ("local", "rehearse"):
            cmd.add_argument("--claude", type=Path, required=True)
            cmd.add_argument("--previous", type=Path, required=True, help="genuine 2.6.1 release folder")
        if name == "rehearse":
            live.arguments(cmd)
        if name in ("sign", "tag", "catalog"):
            cmd.add_argument("--key", type=Path, required=True)
        if name == "public-check":
            cmd.add_argument("--image", required=True, help="clean Linux image with curl, ssh-keygen and CA certificates")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        steps = {"check": check, "build": lambda: run(sys.executable, "tools/build.py", "release", "--out", args.out),
                 "ci": lambda: ci(args.dist), "local": lambda: candidate(args, Path(temp)),
                 "sign": lambda: sign(args.dist / SUMS, args.key), "verify": lambda: verify(args.dist),
                 "rehearse": lambda: candidate(args, Path(temp)), "tag": lambda: tag(args.key),
                 "draft": lambda: promote(args.dist, True), "publish": lambda: promote(args.dist, False),
                 "public-check": lambda: public_check(args.image), "finish": lambda: finish(args.work),
                 "catalog": lambda: catalog(args.key.resolve(), Path(temp))}
        steps[args.command]()
    print(f"{TITLE}: {args.command} passed")


if __name__ == "__main__":
    try:
        main()
    except (util.CharmerError, OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, tarfile.TarError) as exc:
        sys.exit(util.clean(exc))
