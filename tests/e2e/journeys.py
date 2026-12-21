"""One installation for the everyday journeys; a separate genuine 2.6.1 for upgrade."""

import hashlib
import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from tests.e2e.fixture import HOST, KEY, Server
from tests.e2e.term import Terminal, child


def read(path):
    return json.loads(path.read_text())


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


class Installation(unittest.TestCase):
    def setUp(self):
        self.kit = Path(os.environ["CHARMER_TEST_KIT"])
        self.client = Path(os.environ["CHARMER_TEST_CLAUDE"])
        self.version = os.environ["CHARMER_TEST_CLAUDE_VERSION"]
        self.a, self.b = self.kit / "A", self.kit / "B"
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.project = self.home / "project"
        self.project.mkdir()
        self.cm = self.home / ".local/bin/charmer"
        self.config = self.home / ".config/charmer"
        self.state = self.home / ".local/state/charmer"
        self.current = self.home / ".local/share/charmer/install/current"
        self.env = dict(os.environ, HOME=str(self.home), SHELL="/bin/bash", CLAUDE_CODE_TMPDIR=os.environ["TMPDIR"])
        self.env["PATH"] = f"{self.cm.parent}:{os.environ['PATH']}"
        self.chat = self.enterContext(Server(self.home))
        self.addCleanup(self.stop)

    def stop(self):
        if self.cm.exists():
            self.command("gateway", "stop")

    def command(self, *args, status=0, env=None, program=None, stdout=False):
        with child([program or self.cm, *args], cwd=self.project, env=env or self.env, stdin=subprocess.DEVNULL,
                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as p:
            out, err = p.communicate(timeout=100)
        self.assertEqual(p.returncode, status, (args, out[-700:], err[-1000:]))
        return (err if status and not stdout else out).strip()

    def install(self, folder, *options, status=0):
        return self.command(folder / "install.sh", "--from-dir", folder, *options, program="sh", status=status)

    def terminal(self, *args):
        return Terminal([self.cm, *args], cwd=self.project, env=self.env, size=(24, 80))

    def turn(self, server, wire, *args, prompt="turn one"):
        start = len(server.rows)
        out = self.command(*args, "--", "-p", prompt)
        rows = [r for r in server.rows[start:] if r["model"] == wire and r["reply"] in out.splitlines()]
        self.assertTrue(rows, (wire, out, [r["model"] for r in server.rows[start:]]))
        return rows[-1]


class Installed(Installation):
    # The gateway takes a test certificate from SSL_CERT_FILE on Linux only: the keyed journeys run there.
    keyed = {"journey_07_keyed", "journey_08_continue", "journey_09_delegation"}

    def test_journeys(self):
        for name in sorted(n for n in dir(self) if n.startswith("journey_")):
            if name in self.keyed and sys.platform != "linux":
                continue
            print(name, flush=True)
            getattr(self, name)()

    def journey_01_install(self):
        self.release = read(self.a / "MANIFEST.json")["version"]
        bad = self.home / "bad"
        bad.mkdir()
        for file in self.a.iterdir():
            if file.name.endswith(".tar.gz"):
                (bad / file.name).write_bytes(b"tampered")
            else:
                shutil.copy(file, bad)
        self.assertIn("checksum mismatch", self.install(bad, status=1))
        key = bad / "other"
        for args in (["-q", "-t", "ed25519", "-N", "", "-f", key],
                     ["-Y", "sign", "-f", key, "-n", "charmer-release", bad / "SHA256SUMS"]):
            self.command(*args, program="ssh-keygen")
        (bad / "SHA256SUMS.sig").replace(bad / "SHA256SUMS.sshsig")
        self.assertIn("Invalid release signature", self.install(bad, status=1))
        self.assertFalse((self.home / ".local").exists())
        self.install(self.a)
        self.assertEqual(self.command("--version"), "charmer " + self.release)

    def journey_02_doctor(self):
        with child([self.cm, "doctor", "--json"], cwd=self.project, env=self.env, stdin=subprocess.DEVNULL,
                   stdout=subprocess.PIPE, text=True) as p:
            report = json.loads(p.communicate(timeout=20)[0])
        self.assertEqual((p.returncode, report["status"]), (1, "blocked"))
        blocked = {c["id"]: c["text"] for c in report["checks"] if c["level"] == "block"}
        self.assertEqual(set(blocked), {"claude", "providers"}, blocked)
        text = self.command("doctor", status=1, stdout=True)
        for sentence in blocked.values():
            self.assertIn(sentence, text)

    def journey_03_pin(self):
        bad = self.home / "bad-client"
        shutil.copyfile(self.client, bad)
        with bad.open("r+b") as f:
            first = f.read(1)[0]
            f.seek(0)
            f.write(bytes([first ^ 1]))
        self.assertIn("checksum", self.command("claude", "--from", bad, status=1))
        bad.unlink()
        path = Path(self.command("claude", "--from", self.client))
        self.assertEqual(path, self.home / ".local/share/charmer/claude" / self.version / "claude")
        self.assertEqual(digest(path), digest(self.client))
        self.owned = path

    def status(self):
        return json.loads(self.command("gateway", "status", "--json"))["gateway"]

    def journey_04_gateway(self):
        self.command("gateway", "start")
        info = self.status()
        self.assertEqual(info["state"], "running")
        self.port = int(info["endpoint"].split(":")[-1])
        self.assertEqual(info["endpoint"], f"http://{HOST}:{self.port}")
        with socket.create_connection((HOST, self.port), 2):
            pass
        if sys.platform == "linux":
            # A network-less namespace has only lo. A wildcard listener still accepts 127.0.0.2.
            with socket.socket() as control:
                control.bind(("0.0.0.0", 0))
                control.listen()
                with socket.create_connection(("127.0.0.2", control.getsockname()[1]), 2):
                    pass
                with self.assertRaises(ConnectionRefusedError):
                    socket.create_connection(("127.0.0.2", self.port), 2).close()
        self.stop()
        self.assertEqual(self.status()["state"], "stopped")
        # An account model missing from the pinned gateway's list passes every other check and fails at the first turn.
        record = self.home / ".local/share/charmer/auth/claude-fixture.json"
        record.write_text(json.dumps({"type": "claude", "email": "fake@example.invalid", "access_token": "fake",
                                      "expired": "2099-01-01T00:00:00Z"}))
        record.chmod(0o600)
        self.command("gateway", "start")
        with child([self.cm, "doctor", "--json"], cwd=self.project, env=self.env, stdin=subprocess.DEVNULL,
                   stdout=subprocess.PIPE, text=True) as p:
            levels = {c["id"]: c["level"] for c in json.loads(p.communicate(timeout=20)[0])["checks"]}
        self.assertEqual((levels.get("running"), levels.get("served")), ("ok", None))
        self.stop()
        record.unlink()

    def journey_05_foreign_port(self):
        self.command("providers", "add", "chat", "--kind", "openai", "--url", self.chat.url + "/v1")
        self.command("models", "add", "chat", "wire-b", "--as", "local-b")
        with Server(self.home, self.port) as foreign:
            for args in [("gateway", "start"), ("direct", "local-b", "--", "-p", "refuse")]:
                self.assertIn(f"port {self.port}", self.command(*args, status=1))
            self.assertFalse(any(r["auth"] for r in foreign.rows))

    def journey_06_keyless(self):
        self.turn(self.chat, "wire-b", "direct", "local-b")
        self.assertFalse(any(r["auth"] for r in self.chat.rows))

    def journey_07_keyed(self):
        self.messages = self.enterContext(Server(self.home, tls=True))
        self.env["SSL_CERT_FILE"] = str(self.messages.cert)
        self.stop()
        self.command("providers", "add", "messages", "--kind", "anthropic", "--url", self.messages.url,
                     "--key-name", "FIXTURE_KEY")
        with self.terminal("providers", "set-key", "messages") as t:
            t.wait("Key:")
            t.send(KEY + "\r")
            t.finish()
        self.command("models", "add", "messages", "wire-a", "--as", "local-a", "--efforts", "low,high")
        self.first = self.turn(self.messages, "wire-a", "direct", "local-a:high")
        self.assertTrue(self.first["keyed"])
        self.assertEqual(self.first["effort"], "high")

    def journey_08_continue(self):
        reply = self.turn(self.messages, "wire-a", "-c", prompt="turn two")
        self.assertIn(self.first["reply"], reply["carried"])

    def sessions(self):
        return json.loads(self.command("sessions", "list", "--json"))["sessions"]

    def journey_09_delegation(self):
        self.command("models", "add", "messages", "wire-c", "--as", "local-c", "--efforts", "high")
        self.command("profile", "copy", "balanced", "team")
        profile = json.loads(self.command("profile", "show", "team", "--json"))["profile"]
        self.command("profile", "set", "team", *[f"{r}=" for r in profile["agents"]], "lead=local-a",
                     "analyst=local-b", "explorer=local-c")
        self.command("profile", "default", "team")
        for outside in (False, True):
            before = {s: len(s.rows) for s in (self.chat, self.messages)}
            self.messages.roles = ["cm-analyst", "cm-explorer"]
            if not outside:
                out = self.command("--profile", "team", "--", "-p", "delegate")
            else:
                session = next(r for r in self.sessions() if r["profile"] == "team")
                folder = self.state / "scopes" / session["id"]
                path = folder / "settings.json"
                doc = read(path)
                doc["availableModels"] = [s for s in doc["availableModels"] if not s.startswith("charmer-local-b")]
                path.write_text(json.dumps(doc))
                out = self.command("--settings", path, "--model", doc["model"], "--add-dir", folder,
                                   "-p", "delegate", program=self.owned, env=self.env | doc["env"])
            rows = [r for server, start in before.items() for r in server.rows[start:]]
            self.assertTrue(any(r["model"] == "wire-a" and r["result"] and r["reply"] in out.splitlines() for r in rows))
            actual = {r["markers"][0]: r["model"] for r in rows if len(r["markers"]) == 1 and not r["result"]}
            self.assertEqual(actual, {"cm-analyst": "wire-a" if outside else "wire-b", "cm-explorer": "wire-c"})
        self.assertFalse(any(r["keyed"] for r in self.chat.rows))

    def journey_10_token(self):
        conn = http.client.HTTPConnection(HOST, self.port, timeout=3)
        try:
            conn.request("GET", "/v1/models")
            self.assertEqual(conn.getresponse().status, 401)
        finally:
            conn.close()
        env = dict(self.env, ANTHROPIC_BASE_URL=self.chat.url)
        self.assertEqual(self.command("token", env=env, status=1, stdout=True), "")

    def journey_11_liveness(self):
        self.chat.script = lambda body, row: row.update(held=True)
        with child([self.cm, "direct", "local-b", "--", "-p", "hold"], env=self.env, cwd=self.project,
                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True) as p:
            end = time.monotonic() + 15
            while not self.chat.started.exists() and time.monotonic() < end:
                time.sleep(0.05)
            self.assertTrue(self.chat.started.exists())
            live, = [r for r in self.sessions() if r["running"]]
            sid = live["id"]
            self.assertIn("running", self.command("sessions", "forget", sid, "--yes", status=1))
            self.chat.release.touch()
            self.assertIn(self.chat.rows[-1]["reply"], p.communicate(timeout=20)[0])
            self.assertEqual(p.returncode, 0)
        self.chat.script = None
        self.assertFalse(next(r for r in self.sessions() if r["id"] == sid)["running"])
        self.command("sessions", "forget", sid, "--yes")
        self.assertFalse(any(r["id"] == sid for r in self.sessions()))

    def journey_12_discovery(self):
        self.command("models", "refresh")
        self.chat.models.append("wire-new")
        self.command("models", "refresh")
        self.assertIn("chat wire-new", self.command("models", "new"))
        with self.terminal() as t:
            t.wait("1 new model · c to see it")
            t.send("c")
            t.wait("1 new: wire-new")
            t.send("a")  # The cursor is already on the provider.
            t.wait("Add model.*new 20..-..-.. wire-new.*added wire-b")
            t.send("\r")
            t.wait("Short name: wire-new")
            t.send("\r")
            t.wait("Added wire-new")
            t.send("q")
            t.wait("Lead")
            self.assertNotIn("new model", t.text(t.cursor))
            t.send("q")
            t.finish()
        self.turn(self.chat, "wire-new", "direct", "wire-new")

    def journey_13_update(self):
        new = read(self.b / "MANIFEST.json")["version"]
        self.assertIn(new, self.command("update", "--from-dir", self.b, "--yes"))
        self.assertIn("is up to date", self.command("update", "--from-dir", self.b))
        self.command("gateway", "restart")
        self.assertEqual(self.status()["version"], new)
        self.assertIn(self.release, self.command("update", "--rollback", "--yes"))
        self.assertEqual(self.command("--version"), "charmer " + self.release)

    def journey_15_card(self):
        if "team" not in self.command("profile", "list"):  # the delegation journey did not run
            self.command("profile", "copy", "direct", "team")
            self.command("profile", "set", "team", "lead=local-b")
            self.command("profile", "default", "team")
        self.command("profile", "copy", "team", "z-copy")
        with self.terminal() as t:
            t.wait("team.*Lead")
            t.send("\t")
            t.wait("z-copy")
            t.send("p")
            t.wait("Profiles")
            t.send("x")
            t.wait("Remove profile.*Cancel")
            # Enter must cancel. Reopening the same dialog proves which button had focus.
            t.send("\r")
            t.wait("z-copy")
            t.send("x")
            t.wait("Remove profile.*Cancel")
            t.send("y")
            t.wait("Removed z-copy")
            t.send("q")
            t.wait("team.*Lead")
            t.send("q")
            t.finish()
        self.assertNotIn("z-copy", self.command("profile", "list"))

    def journey_16_no_terminal(self):
        self.assertRegex(self.command(status=1), "--profile.*direct")


class Upgrade(Installation):
    def verify_legacy(self, old):
        signers = Path(__file__).parents[2] / "src/charmer/data/release-trust/allowed_signers"
        sums = (old / "SHA256SUMS").read_bytes()
        subprocess.run(["ssh-keygen", "-Y", "verify", "-n", "charmer-release", "-I", "release@charmer",
                        "-f", signers, "-s", old / "SHA256SUMS.sshsig"], input=sums, check=True)
        hashes = {name: sha for sha, name in (line.split() for line in sums.decode().splitlines())}
        for name in ("install.sh", "MANIFEST.json", "charmer-2.6.1-linux-x86_64.tar.gz"):
            self.assertEqual(digest(old / name), hashes[name])
        doc = read(old / "MANIFEST.json")
        self.assertEqual((doc["version"], doc["test_build"]), ("2.6.1", False))
        pin = doc["claude_code"]["platforms"]["linux-x64"]
        self.assertEqual(digest(self.kit / "claude-2.1.326"), pin["sha256"])

    def legacy_files(self):
        files = [*self.config.glob("*.json"), *self.config.glob("profiles/*.json"),
                 *self.config.glob("providers.d/*.json"), *self.state.glob("sessions/*.json"),
                 self.config / "secrets/provider-keys.env", self.config / "config.yaml", self.state / "state-version"]
        return {p: digest(p) for p in files if p.name not in ("charmer.json", "gateway.json")}

    def test_journey_14(self):
        old = self.kit / "legacy"
        self.verify_legacy(old)
        self.config.mkdir(mode=0o700, parents=True)
        endpoint = self.config / "endpoint.json"
        endpoint.write_text(json.dumps(dict(version=1, host=HOST, port=19321)))
        endpoint.chmod(0o600)
        self.install(old, "--no-setup", "--no-modify-path")
        self.assertIn("charmer 2.6.1", self.command("--version"))
        self.command("setup", "--step", "claude", "--claude-from", self.kit / "claude-2.1.326")
        self.command("setup", "--step", "gateway")
        self.command("providers", "add", "--preset", "lan-openai-compatible", "--as", "lab",
                     "--base-url", self.chat.url + "/v1")
        self.command("models", "add", "lab", "wire-b", "--context", "200000", "--source", "operator", "--as", "custom-lab")
        with self.terminal("models", "admit", "custom-lab") as t:
            t.wait(r"\[y/N\]")
            t.send("y\r")
            t.finish()
        self.command("profile", "duplicate", "balanced", "old-profile")
        keys = self.config / "secrets/provider-keys.env"
        keys.parent.mkdir(mode=0o700, exist_ok=True)
        keys.write_text("LAB_TEST_KEY=fixture-only\n")
        keys.chmod(0o600)
        first = self.turn(self.chat, "wire-b", "direct", "--model", "custom-lab")
        self.stop()
        sid, = [p.stem for p in (self.state / "sessions").glob("*.json")]
        before = self.legacy_files()
        pin = self.home / ".local/share/claude/versions" / self.version
        pin.parent.mkdir(parents=True)
        shutil.copyfile(self.client, pin)
        pin.chmod(0o700)
        genuine = os.environ.get("CHARMER_TEST_GENUINE") == "1"
        self.assertEqual(read(self.a / "MANIFEST.json")["test_build"], not genuine)
        if not genuine:
            trust, = self.current.glob("lib/python*/site-packages/charmer/data/release-trust/allowed_signers")
            shutil.copyfile(self.kit / "allowed_signers", trust)
        self.command("update", "--from-dir", self.a, "--yes")
        self.assertIn("old-profile", self.command("profile", "list"))
        self.assertIn(sid, self.command("sessions", "list"))
        second = self.turn(self.chat, "wire-b", "-r", sid, prompt="turn two")
        self.assertIn(first["reply"], second["carried"])
        self.assertEqual(self.legacy_files(), before)
        self.command("update", "--rollback", "--yes")
        self.assertIn("charmer 2.6.1", self.command("--version"))
        self.command("gateway", "restart")
        self.command("doctor", "--repair-all")
        self.command("doctor")
        last = self.turn(self.chat, "wire-b", "-r", sid, prompt="turn three")
        self.assertIn(first["reply"], last["carried"])
