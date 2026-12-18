import hashlib
import io
import os
import shutil
import signal
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import charmer
from charmer import catalog, gateway, importer, update, util

FIXTURE = Path(__file__).parent / "fixtures/home-2.6.1"


def hashes(home):
    return {p.relative_to(home): hashlib.sha256(p.read_bytes()).digest() for p in home.rglob("*") if p.is_file()}


class ImportTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, HOME=str(self.home)))
        self.err = self.enterContext(patch("sys.stderr", new_callable=io.StringIO))
        self.bind = self.enterContext(patch("socket.socket")).return_value.__enter__.return_value.bind
        self.cfg = util.config_dir()
        self.config = self.cfg / "charmer.json"
        self.records = util.state_dir() / "records"

    def test_import_once_and_leave_old_home_untouched(self):
        shutil.copytree(FIXTURE, self.home, dirs_exist_ok=True)
        before = hashes(self.home)
        self.assertTrue(importer.needed())
        summary = importer.run()
        self.assertFalse(importer.needed())
        self.bind.assert_not_called()
        doc = util.read_json(self.config)
        self.assertEqual(doc["imported"], summary)
        self.assertEqual(summary["from"], "2.6.1")
        self.assertIn("1 profile", summary["summary"])
        for detail in ("2 providers, 3 models, 4 sessions", "route approvals", "admissions", "workshop headers"):
            self.assertIn(detail, summary["summary"])
        self.assertEqual(doc["settings"], dict(default_profile="workshop", env_keep=["EXAMPLE_REGION"], port=19321,
                         key_file="~/.config/example/provider-keys.env", compact_percent=82, review_rounds=3,
                         window_ceiling=500000, proxy="http://proxy.example:3128", auto_refresh=True))
        self.assertEqual(doc["consents"], {})
        self.assertEqual(doc["profiles"], {"workshop": dict(lead="custom-lab:high", compact_percent=85,
                         agents={"cm-reviewer": "custom-flash:high", "cm-implementer": "sol:xhigh"},
                         description="Example project", explore="native", plan="off", general_purpose="off", workflows="off")})
        self.assertEqual(doc["providers"], {
            "mistral": {"key_name": "USER_MISTRAL_API_KEY"}, "kimi": {"disabled": True}, "openai": {"via": "key"},
            "workshop": dict(name="Workshop", kind="anthropic", family="example", base_url="https://lab.example",
                             key_name="LAB_API_KEY", key_header="x-api-key",
                             listing={"url": "https://lab.example/v1/models", "auth": True})})
        cat = catalog.load()
        self.assertEqual(catalog.resolve(cat, "custom-flash"), "mistral-flash")
        self.assertEqual(doc["models"]["custom-small"], dict(wire="example-small", name="Small", provider="mistral",
                         efforts=["medium"], default_effort="medium", family="example", lead=False, context=131072))
        self.assertEqual(doc["models"]["custom-lab"]["efforts"], ["high"])
        self.assertTrue(cat.models["custom-lab"]["lead"])
        first, pinned, pending, switched = [util.read_json(p) for p in sorted(self.records.glob("*.json"))]
        self.assertEqual(first, dict(id="11111111-1111-4111-8111-111111111111", version=5, epoch=3, generation=2,
                         runtime_id="55555555-5555-4555-8555-555555555555", cwd="/example/project", title="Example",
                         profile="direct", lineup=None, lead=None, no_subagents=False, forked_from=None,
                         created="2026-11-19T09:00:00Z", last_used="2026-11-20T10:00:00Z"))
        self.assertTrue(pinned["no_subagents"])
        self.assertEqual(pinned["forked_from"], first["id"])
        self.assertIsNone(pinned["profile"])
        self.assertEqual(pinned["lineup"], dict(lead="opus:high", agents={}, compact_percent=80, explore="off",
                                                plan="off", general_purpose="off", workflows="off"))
        self.assertIsNone(pending["profile"])
        self.assertEqual(pending["lineup"]["agents"], {"cm-analyst": "custom-flash:high"})
        self.assertEqual(pending["lineup"]["lead"], "sol:high")
        self.assertEqual(switched["lineup"]["lead"], "astra:xhigh")
        self.assertEqual(switched["lineup"]["compact_percent"], 82)
        self.assertEqual(switched["lineup"]["agents"], {"cm-explorer": "sol:high"})
        after = hashes(self.home)
        outputs = [self.config, self.config.with_suffix(".json.lock"), *self.records.glob("*.json")]
        allowed = {p.relative_to(self.home) for p in outputs}
        self.assertEqual({k: v for k, v in after.items() if k not in allowed}, before)
        self.assertEqual(importer.run(), {})
        self.assertEqual(self.err.getvalue(), summary["summary"] + "\n")
        self.assertEqual(hashes(self.home), after)
        self.config.unlink()
        dest = self.records / (first["id"] + ".json")
        util.write_json(dest, dict(first, title="New title"))
        importer.run()
        self.assertEqual(util.read_json(dest)["title"], "New title")

    def test_xdg_edited_seed_pending_profile_and_skips(self):
        other = self.home / "old"
        shutil.copytree(FIXTURE, other)
        cfg = other / ".config/charmer"
        state = other / ".local/state/charmer"
        seed = cfg / "profiles/direct.json"
        util.write_json(seed, dict(util.read_json(seed), description="Edited"))
        util.write_json(state / "operator-evidence.json", {})
        for name in ("early", "earlier"):
            util.write_json(state / f"sessions/{name}.json", {"version": 3})
        util.write_private(cfg / "profiles/bad.json", "{")
        util.write_private(cfg / "profiles/.old.json", "{")
        pending = next((state / "sessions").glob("333*.json"))
        change = dict(kind="profile", follow=True, profile="max", document=None)
        util.write_json(pending, dict(util.read_json(pending), pending=change))
        util.write_json(self.cfg / "endpoint.json", {"port": 19123})
        before = hashes(other)
        with patch.dict(os.environ, XDG_CONFIG_HOME=str(cfg.parent), XDG_STATE_HOME=str(state.parent)):
            text = importer.run()["summary"]
        self.assertEqual(catalog.load().profiles["direct"]["description"], "Edited")
        self.assertEqual(catalog.config()["settings"]["port"], 19123)
        self.assertIsNone(catalog.config()["settings"]["key_file"])
        self.assertEqual(util.read_json(self.records / pending.name)["profile"], "max")
        self.assertNotIn(".old.json", text)
        self.assertNotIn("early", text)
        for detail in ("Kept your own direct instead of the built-in; charmer profile rm NAME deletes yours",
                       "2 session records", "bad.json", "qualification evidence"):
            self.assertIn(detail, text)
        self.assertEqual(hashes(other), before)

    def test_lan_and_shipped_lines(self):
        for name, host in (("local", "box.lan"), ("remote", "invalid.example")):
            p = dict(kind="openai-compatible-lan", auth={"kind": "none"}, independence_family="example",
                     display="Lab", base_url="http://" + host, network="lan")
            util.write_json(self.cfg / f"providers.d/{name}.json", dict(provider=p, lines={}))
        data = util.read_json(FIXTURE / ".config/charmer/providers.d/mistral.json")
        util.write_json(self.cfg / "providers.d/openai.json", {"lines": data["lines"]})
        text = importer.run()["summary"]
        self.assertNotIn("network", text)
        self.assertIn("remote.json", text)
        cat = catalog.load()
        self.assertNotIn("remote", cat.providers)
        self.assertNotIn("key_name", cat.providers["local"])
        self.assertEqual(cat.models["custom-small"]["provider"], "openai")

    def test_an_untouched_built_in_profile_needs_no_recorded_digest(self):
        shutil.copytree(FIXTURE, self.home, dirs_exist_ok=True)
        recorded = self.cfg / "profiles/.seed-digests.json"
        self.assertEqual(util.read_json(recorded)["seeds"]["direct"]["digest"], "sha256:" + importer.SHIPPED["direct"])
        recorded.unlink()  # as for profile files older than the record
        importer.run()
        self.assertNotIn("direct", catalog.config()["profiles"])

    def test_an_untouched_built_in_profile_that_charmer_3_dropped_is_kept(self):
        shutil.copytree(FIXTURE, self.home, dirs_exist_ok=True)
        folder = self.cfg / "profiles"
        shutil.copyfile(folder / "direct.json", folder / "quality.json")
        digests = util.read_json(folder / ".seed-digests.json")
        digests["seeds"]["quality"] = digests["seeds"]["direct"]
        util.write_json(folder / ".seed-digests.json", digests)
        importer.run()
        saved = catalog.config()["profiles"]
        self.assertIn("quality", saved)
        self.assertNotIn("direct", saved)

    def test_a_file_that_would_not_load_is_skipped_whole(self):
        doc = util.read_json(FIXTURE / ".config/charmer/providers.d/workshop.json")
        doc["lines"]["opus"] = dict(doc["lines"]["custom-lab"], wire_model="lab-v2")  # a built-in model name
        util.write_json(self.cfg / "providers.d/workshop.json", doc)
        self.assertIn("workshop.json", importer.run()["summary"])
        self.assertNotIn("workshop", catalog.config()["providers"])
        self.assertEqual(catalog.config()["models"], {})
        self.assertNotEqual(catalog.load().models["opus"]["wire"], "lab-v2")

    def test_keyed_http_provider_and_its_lines_are_skipped_with_a_fix(self):
        doc = util.read_json(FIXTURE / ".config/charmer/providers.d/workshop.json")
        doc["provider"]["base_url"] = "http://box.lan"
        util.write_json(self.cfg / "providers.d/workshop.json", doc)
        summary = importer.run()["summary"]
        self.assertIn("workshop: use https, or no key", summary)
        self.assertNotIn("workshop.json", summary)
        self.assertNotIn("workshop", catalog.config()["providers"])
        self.assertNotIn("custom-lab", catalog.config()["models"])

    def test_old_port(self):
        util.write_private(self.cfg / "config.yaml", "not opened")
        importer.run()
        self.bind.assert_not_called()
        self.assertEqual(catalog.config()["settings"]["port"], 8317)

    def test_bad_endpoint_falls_back_without_opening_old_token(self):
        util.write_json(self.cfg / "endpoint.json", {"port": -1})
        util.write_private(self.cfg / "api-key", "synthetic")
        open_file = Path.open

        def guard(path, *args, **kwargs):
            self.assertNotEqual(path, self.cfg / "api-key")
            return open_file(path, *args, **kwargs)

        with patch.object(Path, "open", guard):
            self.assertIn("endpoint.json", importer.run()["summary"])
        self.assertEqual(catalog.config()["settings"]["port"], 8317)

    def test_first_free_port_only_once(self):
        self.bind.side_effect = [OSError(), None]
        self.assertEqual(importer.run(), {})
        self.assertEqual(self.err.getvalue(), "")
        self.assertEqual(catalog.config()["settings"], dict(catalog.SETTINGS_DEFAULTS, port=18318))
        importer.run()
        self.assertEqual(self.bind.call_count, 2)

    def test_no_ports(self):
        self.bind.side_effect = OSError
        with self.assertRaises(util.CharmerError):
            importer.run()
        self.assertEqual(self.bind.call_count, 20)
        self.assertFalse(self.config.exists())


class TakeoverTest(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, HOME=home, PATH=f"{home}/bin"))
        manager = util.home() / "bin/systemctl"
        util.write_private(manager, '''#!/bin/sh
echo "$*" >> "$HOME/calls"
case "$2" in
    is-enabled) [ "$ENABLED" = yes ] ;;
    is-active) [ "$ACTIVE" = yes ] ;;
    disable|enable|start) exit 0 ;;
    *) exit 1 ;;
esac
''')
        manager.chmod(0o700)
        self.calls = util.home() / "calls"
        self.kill = self.enterContext(patch("os.kill"))
        self.confirm = self.enterContext(patch.object(charmer, "tui", create=True)).confirm
        binary = util.install_root() / "versions/2.6.1/libexec/charmer/cli-proxy-api"
        self.processes = [(123, os.getuid(), [str(binary), "--config", str(util.config_dir() / "config.yaml")])]
        self.enterContext(patch.object(util, "processes", return_value=self.processes))
        self.unit = util.home() / ".config/systemd/user/charmer-gateway.service"
        self.kill.side_effect = lambda *_: self.processes.clear()

    def test_live_sessions_and_hold(self):
        util.write_private(self.unit, "unit")
        self.enterContext(patch.dict(os.environ, ACTIVE="yes"))
        util.write_json(gateway.workdir() / "persistence-hold.json", {"holds": [{"instance": "example"}]})
        for name, helper in (("older", "charmer-gateway-token"), ("newer", "charmer token")):
            folder = util.state_dir() / "scopes" / name
            util.write_json(folder / "settings.json", {"apiKeyHelper": helper})
            self.processes.append((456, os.getuid(), ["client", "--add-dir", str(folder)]))
        with self.assertRaisesRegex(util.CharmerError, "older.*unsaved sign-in"):
            importer.takeover(False)
        self.confirm.return_value = False
        self.assertFalse(importer.takeover(True))
        self.assertNotIn("newer", self.confirm.call_args.args[1])
        self.assertIn("older", self.confirm.call_args.args[1])
        self.assertIn("unsaved sign-in", self.confirm.call_args.args[1])
        self.kill.assert_not_called()
        self.assertFalse(self.calls.exists())
        self.confirm.return_value = True
        self.assertTrue(importer.takeover(True))
        self.assertIn("--user disable --now " + self.unit.name, self.calls.read_text())
        self.kill.assert_called_once_with(123, signal.SIGTERM)

    def test_yes_answers_even_without_a_terminal_and_still_warns(self):
        folder = util.state_dir() / "scopes/older"
        util.write_json(folder / "settings.json", {"apiKeyHelper": "charmer-gateway-token"})
        util.write_json(gateway.workdir() / "persistence-hold.json", {"holds": [1]})
        pid = self.enterContext(patch.object(util, "session_pid", return_value=456))
        with patch("sys.stderr", new_callable=io.StringIO) as err:
            self.assertTrue(importer.takeover(False, yes=True))
        pid.assert_called_once_with(folder)
        self.confirm.assert_not_called()
        self.assertIn("unsaved sign-in", err.getvalue())
        self.kill.assert_called_once_with(123, signal.SIGTERM)

    def test_rollback_restores_only_the_unit_states_changed_by_takeover(self):
        util.write_private(self.unit, "unit")
        root = util.install_root()
        for version in ("2.6.1", "3.0.0"):
            util.write_json(root / "versions" / version / "MANIFEST.json", dict(version=version, target="test"))
        for enabled, active, restore in (("no", "no", None), ("no", "yes", ["start"]), ("yes", "no", ["enable"]),
                                         ("yes", "yes", ["enable", "start"])):
            with self.subTest(enabled=enabled, active=active), patch.dict(os.environ, ENABLED=enabled, ACTIVE=active):
                update._switch(root, "2.6.1", "3.0.0")
                self.calls.write_text("")
                self.assertTrue(importer.takeover(False))
                update.rollback(lambda _: True)
                calls = ["is-enabled", "is-active", *(["disable --now", *restore] if restore else [])]
                self.assertEqual(self.calls.read_text().splitlines(), [f"--user {cmd} {self.unit.name}" for cmd in calls])

    def test_no_unit(self):
        util.write_json(gateway.workdir() / "persistence-hold.json", {"holds": [1]})
        old = gateway.find()
        terminate = self.enterContext(patch.object(gateway, "terminate", wraps=gateway.terminate))
        with patch("sys.stderr", new_callable=io.StringIO) as err:
            self.assertTrue(importer.takeover(False))
        terminate.assert_called_once_with(old)
        self.assertIn("unsaved sign-in", err.getvalue())
        self.assertFalse(self.calls.exists())
        self.confirm.assert_not_called()
        self.kill.assert_called_once_with(123, signal.SIGTERM)

    def test_process_replaced_during_disable(self):
        util.write_private(self.unit, "unit")

        def replace(command, **kwargs):
            if "disable" in command:
                saved = catalog.config()["imported"]
                self.assertTrue(saved["unit_disabled"] and saved["unit_stopped"])
                self.processes[0][2][2] = str(gateway.config_path())
            return subprocess.CompletedProcess(command, 0)

        with patch("subprocess.run", side_effect=replace):
            self.assertTrue(importer.takeover(False))
        self.kill.assert_not_called()

    def test_no_manager_and_timeout(self):
        util.write_private(self.unit, "unit")
        self.enterContext(patch.dict(os.environ, PATH=str(util.home())))
        self.kill.side_effect = None
        with patch("time.monotonic", side_effect=[0, 30]), self.assertRaisesRegex(util.CharmerError, "30 seconds"):
            importer.takeover(False)
        self.assertNotIn("imported", catalog.config())
