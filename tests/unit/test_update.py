import contextlib
import gzip
import hashlib
import io
import json
import os
import shutil
import ssl
import subprocess
import tarfile
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

import charmer
from charmer import claude, creds, net, update, util
from charmer.util import CharmerError

TARGET = "linux-x86_64"
KEYGEN = shutil.which("ssh-keygen")
ROOT = Path(__file__).resolve().parents[2]


def digest(data):
    return hashlib.sha256(data).hexdigest()


def client(version="2.1.400", data=b"test"):
    return {"version": version, "platforms": {claude.host(): {"size": len(data), "sha256": digest(data)}}}


def contract(entry):
    return {"version": 2, "verified": [entry]}


def manifest(version, entry):
    return {"format": 1, "name": "charmer", "version": version, "state_format": 4,
            "release_date": "2026-12-18", "claude_code": entry}


def write(path, data, mode=0o600):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    path.chmod(mode)
    return path


class Home(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.home = Path(temp)
        self.root = self.home / ".local/share/charmer/install"
        self.enterContext(mock.patch.dict(os.environ, HOME=temp, SHELL="/bin/bash"))
        self.enterContext(mock.patch.object(claude, "CONTRACT", self.home / "pin.json"))
        self.enterContext(mock.patch.object(shutil, "which", return_value=None))
        self.processes = self.enterContext(mock.patch.object(util, "processes", return_value=[]))
        self.sync = self.enterContext(mock.patch.object(os, "sync"))
        self.gateway = self.enterContext(mock.patch.object(charmer, "gateway", create=True))
        self.gateway.find.return_value = None
        self.creds = self.enterContext(mock.patch.object(charmer, "creds", create=True))
        self.creds.key_path.return_value = self.home / "outside.env"
        util.write_json(claude.CONTRACT, contract(client()))

    def installed(self, version="3.0.0", entry=None, link="current"):
        folder = self.root / "versions" / version
        doc = manifest(version, entry or client())
        util.write_json(folder / "MANIFEST.json", dict(doc, target=TARGET, gateway={"sha256": "ab" * 32}))
        if link:
            (self.root / link).symlink_to(f"versions/{version}")
        return folder


class Network(Home):
    def test_ca_override_and_distro_fallback(self):
        with mock.patch.dict(os.environ, SSL_CERT_FILE=str(self.home / "missing"), SSL_CERT_DIR=""):
            ctx = net.context()
            self.assertEqual(ctx.get_ca_certs(), [])
            self.assertTrue(ctx.check_hostname)
            self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
        with mock.patch.dict(os.environ, SSL_CERT_FILE="", SSL_CERT_DIR=""), \
                mock.patch.object(ssl, "get_default_verify_paths", return_value=mock.Mock(cafile=None, capath=None)), \
                mock.patch.object(os.path, "isfile", side_effect=lambda p: p == net.BUNDLES[1]), \
                mock.patch.object(ssl, "create_default_context") as create:
            net.context()
            create.assert_called_once_with(cafile=net.BUNDLES[1], capath=None)

    def test_bounded_get_and_redirect_policy(self):
        with mock.patch.object(urllib.request, "build_opener") as opener:
            opener.return_value.open.side_effect = [io.BytesIO(b"1234"), io.BytesIO(b"12345")]
            self.assertEqual(net.get("https://example.test", limit=4, headers={"Authorization": "test"}), b"1234")
            request = opener.return_value.open.call_args.args[0]
            self.assertEqual(request.get_header("Authorization"), "test")
            with self.assertRaises(CharmerError):
                net.get("https://example.test", limit=4)
        for hosts, dest in [((), "https://example.test/"), (net.GITHUB, "http://github.com/"),
                            (net.GITHUB, "https://github.com.bad.test/"),
                            (("downloads.claude.ai",), "https://github.com/")]:
            with self.subTest(dest=dest), self.assertRaises(CharmerError):
                net.Redirects(hosts).redirect_request(request, None, 302, "", {}, dest)
        redirect = net.Redirects(net.GITHUB).redirect_request(request, None, 302, "", {},
                                                              "https://release-assets.githubusercontent.com/file")
        self.assertFalse(redirect.has_header("Authorization"))

    def test_verified_download_progress_short_long_and_corrupt(self):
        progress = mock.Mock()
        dest = self.home / "out"
        with mock.patch.object(net, "_open", return_value=io.BytesIO(b"test")) as opened:
            net.download("https://downloads.claude.ai/build", dest, 4, digest(b"test"), progress)
            self.assertEqual(opened.call_args.args[-1], ("downloads.claude.ai",))
            progress.assert_called_once_with(4, 4)
        for data in (b"tes", b"tests", b"fail"):
            with self.subTest(data=data), self.assertRaises(CharmerError):
                net.download(write(self.home / "source", data), dest, 4, digest(b"test"))


class Client(Home):
    def test_explicit_copy_verified_even_when_already_installed(self):
        with self.assertRaises(CharmerError) as error:
            claude.verify()
        self.assertEqual(error.exception.message, "charmer needs its own copy of Claude Code 2.1.400")
        self.assertEqual(error.exception.fix, "charmer claude")
        owned = claude.ensure(source=write(self.home / "file", b"test"))
        self.assertEqual(owned, claude.path())
        self.assertEqual(owned.stat().st_mode & 0o777, 0o755)
        with self.assertRaises(CharmerError):
            claude.ensure(source=write(self.home / "file", b"fail"))
        claude.verify(full=True)
        owned.write_bytes(b"fail")
        claude.verify()
        with self.assertRaises(CharmerError):
            claude.verify(full=True)
        owned.chmod(0o600)
        with self.assertRaises(CharmerError):
            claude.verify()

    def test_local_candidates_and_consent(self):
        version = claude.pin().version
        original = write(self.home / ".local/share/claude/versions" / version, b"test", 0o444)
        confirm = mock.Mock(return_value=False)
        owned = claude.ensure(confirm=confirm)
        self.assertFalse(owned.samefile(original))
        self.assertEqual(original.stat().st_mode & 0o777, 0o444)
        original.unlink()
        owned.unlink()
        binary = write(self.home / version / "bin", b"test")
        shutil.which.return_value = str(binary)
        self.assertEqual(claude.ensure(confirm=confirm), owned)
        confirm.assert_not_called()
        owned.unlink()
        shutil.which.return_value = str(write(self.home / "other" / "bin", b"test"))
        with self.assertRaises(CharmerError) as error:
            claude.ensure(confirm=confirm)
        self.assertEqual(error.exception.message, "the Claude Code download was cancelled")
        self.assertEqual(error.exception.fix, "charmer claude --from FILE")
        confirm.assert_called_once()
        self.assertFalse(owned.exists())

    def test_three_attempts_cleanup_and_no_replacement_on_failure(self):
        owned = write(claude.path(), b"old")
        with mock.patch.object(net, "_open", side_effect=lambda *args: io.BytesIO(b"bad")) as opened:
            with self.assertRaises(CharmerError):
                claude.ensure(confirm=lambda _: True)
            self.assertEqual(opened.call_count, 3)
            self.assertEqual(opened.call_args.args[0], f"https://downloads.claude.ai/claude-code-releases/2.1.400/{claude.host()}/claude")
        self.assertEqual(owned.read_bytes(), b"old")
        self.assertFalse(owned.with_name("claude.part").exists())

    def test_prune_uses_installed_pins_and_running_client(self):
        self.installed(entry=client("2.1.402"))
        self.installed("2.6.1", client("2.1.326"), "previous")
        folder = util.data_dir() / "claude"
        for pin in ("2.1.402", "2.1.326", "2.1.400", "2.1.399"):
            write(folder / pin / "claude", b"test")
        self.processes.return_value = [(5, os.getuid(), [str(folder / "2.1.399/claude"), "-p"])]
        claude.prune()
        self.assertEqual({p.name for p in folder.iterdir()}, {"2.1.402", "2.1.326", "2.1.399"})


class Releases(Home):
    def setUp(self):
        super().setUp()
        self.installed()
        self.dist = self.home / "release"
        self.dist.mkdir()
        self.version = "3.0.10"
        self.top = f"charmer-{self.version}-{TARGET}"
        self.archive = self.dist / (self.top + ".tar.gz")
        self.doc = manifest(self.version, client())

    def bundle(self, *, extra=None, inner=None, smoke=b"ok", pin=None):
        doc = dict(self.doc, target=TARGET, gateway={"sha256": "ab" * 32})
        doc.update(inner or {})
        files = {"MANIFEST.json": json.dumps(doc).encode(),
                 "runtime/python/bin/python3": b"#!/bin/sh\necho " + smoke + b"\n",
                 "lib/python3.15/site-packages/charmer/data/catalog/native-contract.json":
                     json.dumps(contract(pin or self.doc["claude_code"])).encode()}
        with tarfile.open(self.archive, "w:gz") as tar:
            for name, data in files.items():
                info = tarfile.TarInfo(f"{self.top}/{name}")
                info.mode = 0o755
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
            if extra:
                tar.addfile(extra)
        raw = self.archive.read_bytes()
        self.asset = {"size": len(raw), "sha256": digest(raw), "tar_sha256": digest(gzip.decompress(raw)),
                      "gateway_sha256": "ab" * 32, "target": TARGET}
        self.doc["assets"] = {self.archive.name: self.asset}
        self.metadata()

    def metadata(self):
        raw = json.dumps(self.doc).encode()
        (self.dist / "MANIFEST.json").write_bytes(raw)
        (self.dist / "SHA256SUMS").write_text(f"{digest(raw)}  MANIFEST.json\n{self.asset['sha256']}  {self.archive.name}\n")
        (self.dist / "SHA256SUMS.sshsig").write_bytes(b"stub")

    def apply(self, confirm=lambda _: True):
        with mock.patch.object(update, "verify_signature"):
            return update.apply(update.check(self.dist), confirm)

    def test_version_order_manifest_and_sums(self):
        self.assertTrue(update._newer("3.0.10", "3.0.9"))
        self.assertFalse(update._newer("3.0.1", "3.1.0"))
        for change in ({"version": "3.0.1-dev"}, {"format": 2}, {"name": "other"}):
            with self.assertRaises(CharmerError):
                update._manifest(json.dumps(dict(self.doc, **change)))
        line = b"a" * 64 + b"  file\n"
        self.assertEqual(update._sums(line), {"file": "a" * 64})
        for invalid in (line * 2, line + b"bad", line.replace(b"file", b"../file")):
            with self.assertRaises(CharmerError):
                update._sums(invalid)
        with mock.patch.object(net, "get", return_value=json.dumps(self.doc).encode()) as get:
            self.assertEqual(update.check().version, self.version)
            get.assert_called_once_with(update.RELEASES + "/latest/download/MANIFEST.json", hosts=net.GITHUB)

    @unittest.skipUnless(KEYGEN, "OpenSSH required")
    def test_real_signature_and_tampering(self):
        self.bundle()
        key = self.home / "test_key"
        sums = self.dist / "SHA256SUMS"
        subprocess.run([KEYGEN, "-q", "-t", "ed25519", "-N", "", "-C", "test", "-f", key], check=True)
        subprocess.run([KEYGEN, "-q", "-Y", "sign", "-f", key, "-n", "charmer-release", sums], check=True)
        sums.with_suffix(".sig").replace(sums.with_suffix(".sshsig"))
        trust = self.home / "allowed_signers"
        trust.write_text("release@charmer " + key.with_suffix(".pub").read_text())
        with mock.patch.object(update, "SIGNERS", trust):
            release = update.check(self.dist)
            sums.write_bytes(sums.read_bytes() + b"\n")
            with self.assertRaisesRegex(CharmerError, "signature"):
                update.apply(release, lambda _: True)
            sums.write_bytes(sums.read_bytes()[:-1])
            self.assertIn(self.version, update.apply(release, lambda _: True))
        self.assertIsNone(update.check(self.dist))
        self.gateway.stop.assert_not_called()

    def test_missing_verifier_and_malformed_asset(self):
        self.bundle()
        with mock.patch.object(subprocess, "run", side_effect=FileNotFoundError), self.assertRaisesRegex(CharmerError, "OpenSSH"):
            update.apply(update.check(self.dist), lambda _: True)
        self.asset["size"] = -1
        self.metadata()
        with self.assertRaisesRegex(CharmerError, "file size"):
            self.apply()
        self.assertEqual(update.installed().version, "3.0.0")

    def test_invalid_members_inner_manifest_and_smoke(self):
        link = tarfile.TarInfo(self.top + "/link")
        link.type = tarfile.SYMTYPE
        link.linkname = "../outside"
        for options in ({"extra": tarfile.TarInfo("./" + self.top + "/file")}, {"extra": link},
                        {"extra": tarfile.TarInfo("second/file")}, {"inner": {"state_format": 5}},
                        {"inner": {"gateway": {}}}, {"smoke": b"no"}, {"pin": client("2.1.123")}):
            self.bundle(**options)
            with self.subTest(options=options), self.assertRaises(CharmerError):
                self.apply()
        self.assertEqual(update.installed().version, "3.0.0")
        self.assertEqual(list(self.root.glob(".staging-*")), [])

    def test_manifest_bundle_and_tar_checksums(self):
        self.bundle()
        self.asset["tar_sha256"] = "cc" * 32
        self.metadata()
        with self.assertRaisesRegex(CharmerError, "archive checksum"):
            self.apply()
        self.archive.write_bytes(b"wrong")
        with self.assertRaisesRegex(CharmerError, "checksum"):
            self.apply()
        (self.dist / "MANIFEST.json").write_text(json.dumps(self.doc) + "\n")
        with self.assertRaisesRegex(CharmerError, "manifest"):
            self.apply()
        self.doc["state_format"] = 3
        self.metadata()
        with self.assertRaisesRegex(CharmerError, "compatible"):
            self.apply()

    def test_lock_session_and_cancel(self):
        self.bundle()
        for flag in ("CLAUDECODE", "CHARMER_MANAGED_ID"):
            with mock.patch.dict(os.environ, {flag: "1"}), self.assertRaisesRegex(CharmerError, "inside a session"):
                self.apply()
        write(self.root / ".lock/pid", b"101\n")
        self.processes.return_value = [(101, os.getuid(), ["test"])]
        with self.assertRaisesRegex(CharmerError, "charmer 2"):
            self.apply()
        self.processes.return_value = []
        self.assertIsNone(self.apply(lambda _: False))
        self.sync.assert_not_called()

    def test_changed_pin_must_be_ready_before_switch(self):
        self.doc["claude_code"] = client("2.1.401")
        self.bundle()
        with mock.patch.object(net, "_open", side_effect=CharmerError("offline")), self.assertRaises(CharmerError):
            self.apply()
        self.sync.assert_not_called()
        write(self.home / ".local/share/claude/versions/2.1.401", b"test")
        confirm = mock.Mock(return_value=True)
        self.apply(confirm)
        confirm.assert_called_once()
        self.assertIn("2.1.401", confirm.call_args.args[0])
        self.assertEqual((util.data_dir() / "claude/2.1.401/claude").read_bytes(), b"test")

    def test_sync_link_order_prune_and_rollback(self):
        self.bundle()
        live = self.installed("2.5.0", link=None)
        stale = self.installed("2.6.1", link="previous")
        self.gateway.find.return_value = mock.Mock(exe=live / "libexec/charmer/cli-proxy-api")
        steps = []
        self.sync.side_effect = lambda: steps.append("sync")
        replace = Path.replace

        def record(path, dest):
            steps.append(dest.name)
            return replace(path, dest)

        with mock.patch.object(Path, "replace", record):
            self.apply()
        self.assertEqual(steps, ["sync", "previous", "current"])
        self.assertTrue(live.is_dir())
        self.assertFalse(stale.exists())
        self.assertEqual(update.installed(), (self.version, TARGET, "3.0.0"))
        update.rollback(lambda _: True)
        self.assertEqual(update.installed(), ("3.0.0", TARGET, self.version))
        (self.root / "previous").unlink()
        (self.root / "previous").symlink_to("versions/3.0.0")
        self.assertIsNone(update.installed().previous)
        with self.assertRaises(CharmerError) as error:
            update.rollback(lambda _: True)
        self.assertEqual(error.exception.message, "no previous version is installed")
        self.assertEqual(error.exception.fix, "charmer update --check")

    def test_what_goes_wrong_after_the_switch_does_not_hide_the_update(self):
        remove, replace = shutil.rmtree, Path.replace

        def interrupted_after(link):
            def act(path, dest):
                replace(path, dest)
                if dest.name == link:
                    raise KeyboardInterrupt
            return mock.patch.object(Path, "replace", act)

        denied = PermissionError(13, "Permission denied")
        for name, trouble, done in (
            ("before the switch", interrupted_after("previous"), False),
            ("at the switch", interrupted_after("current"), True),
            ("removing old clients", mock.patch.object(claude, "prune", side_effect=KeyboardInterrupt), True),
            ("removing the download", mock.patch.object(shutil, "rmtree", side_effect=KeyboardInterrupt), True),
            ("an old version stays", mock.patch.object(claude, "prune", side_effect=denied), True),
            ("the download stays", mock.patch.object(shutil, "rmtree", side_effect=denied), True),
        ):
            with self.subTest(name):
                remove(self.root)
                self.installed()
                self.bundle()
                with trouble:
                    if done:
                        self.assertIn("Updated to 3.0.10.", self.apply())
                    else:
                        self.assertRaises(KeyboardInterrupt, self.apply)
                self.assertEqual(update.installed().version, self.version if done else "3.0.0")

    def test_a_version_in_use_is_recognized_through_a_linked_home(self):
        live = self.installed("2.5.0", link=None)
        link = self.home.with_name(self.home.name + "-link")
        link.symlink_to(self.home)
        self.addCleanup(link.unlink)
        self.gateway.find.return_value = mock.Mock(exe=live.resolve() / "libexec/charmer/cli-proxy-api")
        self.assertTrue(update._in_use(link / live.relative_to(self.home)))

    def test_legacy_rollback(self):
        self.installed("2.6.1", link="previous")
        scope = util.state_dir() / "scopes/test-id"
        scope.mkdir(parents=True)
        self.processes.return_value = [(10, os.getuid(), ["client", "--add-dir", str(scope)])]
        with self.assertRaisesRegex(CharmerError, "test-id"):
            update.rollback(lambda _: True)
        self.gateway.terminate.assert_not_called()
        self.processes.return_value = []
        util.write_json(util.config_dir() / "charmer.json", {"imported": {"unit_disabled": True}})
        ours = self.gateway.find.return_value = mock.Mock(kind="ours")
        with mock.patch.object(update, "_unit") as unit:
            result = update.rollback(lambda _: True)
            unit.assert_called_once_with("enable")
        self.assertIn("charmer doctor --repair-all", result)
        self.gateway.terminate.assert_called_once_with(ours)
        self.assertEqual(update.installed(), ("2.6.1", TARGET, "3.0.0"))

    def test_legacy_rollback_leaves_the_charmer_2_gateway_running(self):
        self.installed("2.6.1", link="previous")
        self.gateway.find.return_value = mock.Mock(kind="charmer2")
        update.rollback(lambda _: True)
        self.gateway.terminate.assert_not_called()
        self.gateway.stop.assert_not_called()


class Installation(Home):
    def setUp(self):
        super().setUp()
        self.output = self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.errors = self.enterContext(contextlib.redirect_stderr(io.StringIO()))
        self.bundle = self.home / "bundle"
        self.shim = self.home / ".local/bin/charmer"
        self.profile = self.home / ".bashrc"
        util.write_json(self.bundle / "MANIFEST.json", dict(manifest("3.0.0", client()), target=TARGET))

    def test_installer_verifies_without_a_separate_manifest_and_falls_back_only_when_unavailable(self):
        (self.bundle / "MANIFEST.json").unlink()
        commands = self.home / "bin"
        write(commands / "uname", b'#!/bin/sh\ncase "$1" in -s) echo Linux;; -m) echo x86_64;; -r) echo 6;; esac\n', 0o755)
        write(commands / "getconf", b"#!/bin/sh\necho glibc 2.17\n", 0o755)
        env = dict(os.environ, PATH=f"{commands}:{os.environ['PATH']}", SUDO_USER="")
        top = "charmer-3.0.0-linux-x86_64"
        launcher = write(self.bundle / "bin/charmer", b'#!/bin/sh\necho "$1 $CHARMER_NO_MODIFY_PATH"\n', 0o755)
        archive = self.bundle / (top + ".tar.gz")
        with tarfile.open(archive, "w:gz") as tar:
            tar.add(launcher, arcname=top + "/bin/charmer")
        for name in ("SHA256SUMS", "SHA256SUMS.sshsig"):
            write(self.bundle / name, b"bad signature")
        script = (ROOT / "packaging/install.sh").read_text()
        script = script.replace("@VERSION@", "3.0.0").replace("@CHECKSUMS@", f"{digest(archive.read_bytes())}  {archive.name}")
        installer = write(self.home / "install.sh", script.encode())
        cmd = ["sh", installer, "--from-dir", self.bundle, "--no-modify-path"]
        write(commands / "ssh-keygen", b"#!/bin/sh\nexit 1\n", 0o755)
        failed = subprocess.run(cmd, capture_output=True, env=env)
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn(b"Invalid release signature", failed.stderr)
        write(commands / "ssh-keygen", b"#!/bin/sh\necho 'illegal option -- Y' >&2\nexit 1\n", 0o755)
        old = subprocess.run(cmd, capture_output=True, env=env, check=True)
        self.assertIn(b"checksums built into this installer", old.stderr)
        self.assertEqual(old.stdout, b"self-install 1\n")
        other = subprocess.run([*cmd, "--version", "3.0.1"], capture_output=True, env=env)
        self.assertIn(b"Install OpenSSH", other.stderr)
        archive.write_bytes(b"tampered")
        self.assertIn(b"checksum mismatch", subprocess.run(cmd, env=env, capture_output=True).stderr)

    def test_legacy_unit_proxy_commands(self):
        script = ROOT / "packaging/launcher-charmer-proxy.sh"
        subprocess.run(["sh", script, "init", "--prepare-start"], check=True)
        self.assertIn(b"no longer used", subprocess.check_output(["sh", script, "run", "--prepared"]))
        result = subprocess.run(["sh", script, "other"], capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn(b"charmer gateway", result.stderr)

    def test_foreign_shim_symlink_and_path_opt_out(self):
        write(self.shim, b"foreign")
        with self.assertRaises(CharmerError):
            update.self_install(self.bundle)
        self.assertEqual(self.shim.read_bytes(), b"foreign")
        self.shim.unlink()
        self.shim.symlink_to(write(self.home / "foreign", update.MARKER.encode()))
        with self.assertRaises(CharmerError):
            update.self_install(self.bundle)
        self.shim.unlink()
        with mock.patch.dict(os.environ, CHARMER_NO_MODIFY_PATH="1"):
            update.self_install(self.bundle)
        self.assertFalse(self.profile.exists())
        self.assertIn(update.EXPORT, self.output.getvalue())
        self.assertIn(str(self.root / "current/bin/charmer"), self.shim.read_text())

    def test_install_twice_and_uninstall_with_separate_key_question(self):
        self.profile.write_text("# unrelated\n")
        update.self_install(self.bundle)
        update.self_install(self.bundle)
        self.assertEqual(self.profile.read_text(), "# unrelated\n" + update.PATH_LINE)
        foreign = write(self.shim.with_name("charmer-proxy"), b"unmarked")
        outside = write(self.creds.key_path(), b"outside")
        token = write(util.config_dir() / "api-key", b"test")
        auth = write(util.data_dir() / "auth/record", b"test")
        old = write(util.config_dir() / "config.yaml", b"test")
        profile = write(util.config_dir() / "profiles/test", b"test")
        confirm = mock.Mock(return_value=False)
        result = update.uninstall(False, confirm, yes=True)
        self.assertIn("keys and sign-ins", result)
        self.gateway.stop.assert_called_once_with(yes=True)
        confirm.assert_called_once()
        self.assertIn("sign-ins", confirm.call_args.args[0])
        self.assertTrue(all(p.is_file() for p in (outside, token, old, auth, foreign)))
        self.assertFalse(any(p.exists() for p in (self.shim, self.root, profile)))
        self.assertEqual(self.profile.read_text(), "# unrelated\n")
        result = update.uninstall(False, lambda _: True)
        self.assertTrue(outside.exists())
        self.assertFalse(any(p.exists() for p in (token, old, auth)))
        self.assertEqual(result, f"charmer is uninstalled; kept: external key file {outside}")

    def test_cancelled_uninstall_prints_only_the_plan_to_stderr(self):
        self.installed()
        self.assertIsNone(update.uninstall(False, lambda _: False))
        self.gateway.stop.assert_not_called()
        self.assertEqual(update.installed().version, "3.0.0")
        self.assertEqual(self.output.getvalue(), "")
        self.assertIn("Remove charmer", self.errors.getvalue())
        self.assertIn(str(self.creds.key_path()), self.errors.getvalue())

    def test_uninstall_removes_signed_out_accounts_only_with_explicit_confirmation(self):
        self.creds.key_path.return_value = util.config_dir() / "secrets/provider-keys.env"
        for pool in ("codex", "claude", "codex"):
            write(util.data_dir() / f"auth/{pool}-test.json", b"test")
            self.assertEqual(creds.sign_out(pool), 1)
        backups = list(util.data_dir().glob("auth.signed-out.*"))
        self.assertEqual(len(backups), 3)
        result = update.uninstall(True, lambda _: True)
        self.assertEqual(result, "charmer is uninstalled; kept: keys and sign-ins")
        self.assertTrue(all(p.is_dir() for p in backups))
        update.uninstall(False, lambda _: False, yes=True)
        self.assertTrue(all(p.is_dir() for p in backups))
        result = update.uninstall(False, lambda _: True)
        self.assertEqual(result, "charmer is uninstalled; kept: nothing")
        self.assertFalse(list(util.data_dir().glob("auth.signed-out.*")))

    def test_uninstall_refuses_running_sessions_and_honors_keep_credentials(self):
        scope = util.state_dir() / "scopes/live"
        scope.mkdir(parents=True)
        self.processes.return_value = [(3, os.getuid(), ["client", "--add-dir", str(scope)])]
        with self.assertRaises(CharmerError):
            update.uninstall(True, lambda _: True)
        self.gateway.stop.assert_not_called()
        self.processes.return_value = []
        key = write(util.config_dir() / "custom/key", b"test")
        self.creds.key_path.return_value = key
        confirm = mock.Mock()
        update.uninstall(True, confirm, yes=True)
        confirm.assert_not_called()
        self.assertTrue(key.exists())
        self.assertFalse(scope.exists())
