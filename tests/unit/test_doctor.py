import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import charmer
from charmer import catalog, creds, discover, doctor, gateway, profiles, util


class DoctorTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, HOME=str(self.home), clear=True))
        self.enterContext(patch.object(doctor, "POLICY", self.home / "policy"))
        self.enterContext(patch.object(Path, "cwd", return_value=self.home / "project"))
        self.enterContext(patch("platform.system", return_value="Linux"))
        self.enterContext(patch("platform.release", return_value="6.0"))
        self.enterContext(patch("shutil.disk_usage")).return_value.free = 1_000_000_000
        for name in ("claude", "launch", "profiles", "discover", "sessions", "update", "net"):
            self.enterContext(patch.object(charmer, name, create=True))
        charmer.claude.verify.return_value = None
        charmer.launch.trust_needed.return_value = False
        charmer.profiles.default_name.return_value = "balanced"
        charmer.profiles.disconnected.side_effect = profiles.disconnected
        charmer.discover.saved.return_value = {}
        charmer.discover.listing_error.side_effect = discover.listing_error
        charmer.discover.check_stored.return_value = None
        charmer.discover.release_available.return_value = None
        charmer.discover.news.return_value = []
        charmer.sessions.every.return_value = []
        charmer.update.installed.side_effect = util.CharmerError("charmer is not installed")
        self.enterContext(patch.object(util, "launcher", return_value=str(self.home / "launcher")))
        self.enterContext(patch.object(gateway, "binary", return_value=self.home / "binary"))
        for path in (Path(util.launcher()), gateway.binary()):
            path.touch(mode=0o700)
        self.find = self.enterContext(patch.object(gateway, "find", return_value=None))
        self.listening = self.enterContext(patch.object(gateway, "_listening", return_value=False))
        self.served = self.enterContext(patch.object(gateway, "served", return_value=set()))
        self.user = self.home / ".claude/settings.json"
        with catalog.edit_config() as config:
            self.config = config
        self.secret = "example-private-value"
        util.write_private(creds.key_path(), f"MISTRAL_API_KEY={self.secret}\n")

    def check_rows(self, table):
        checks = doctor.run()
        rows = {row.id: row for row in checks}
        for name, level, fix in table:
            with self.subTest(check=name):
                self.assertIn(name, rows)
                self.assertEqual((rows[name].level, rows[name].fix), (level, fix))
        for output in (doctor.as_text(checks), doctor.as_json(checks)):
            self.assertNotIn(self.secret, output)
            self.assertNotIn("a" * 64, output)
        charmer.net.get.assert_not_called()
        charmer.update.check.assert_not_called()
        return checks

    def test_ready_and_json(self):
        checks = self.check_rows([("providers", "ok", None), ("claude", "ok", None), ("files", "ok", None),
                                  ("stopped", "info", None)])
        charmer.claude.verify.assert_called_once_with(full=True)
        self.assertEqual(doctor.status(checks), "ready")
        self.assertIn("mistral (key)", doctor.as_text(checks))
        result = json.loads(doctor.as_json(checks))
        self.assertEqual(result, {"version": 1, "status": "ready", "checks": [vars(c) for c in checks]})
        self.assertEqual(set(result["checks"][0]), {"id", "area", "level", "text", "fix"})
        self.served.assert_not_called()

    def test_summary_agreement(self):
        checks = [doctor.Check("files", "ok", "Files", "Readable."),
                  doctor.Check("listing", "attention", "Providers", "Unavailable.")]
        self.assertTrue(doctor.as_text(checks).endswith("1 check passed, 1 needs attention."))
        self.assertTrue(doctor.as_text(checks * 2).endswith("2 checks passed, 2 need attention."))
        self.assertTrue(doctor.as_text([]).endswith("0 checks passed, 0 need attention."))

    def test_installation_and_first_use(self):
        doctor.platform.release.return_value = "4.4.0-Microsoft"
        doctor.shutil.disk_usage.return_value.free = 0
        charmer.claude.verify.side_effect = util.CharmerError(self.secret)
        charmer.launch.trust_needed.return_value = True
        charmer.profiles.default_name.return_value = None
        for path in (Path(util.launcher()), gateway.binary(), creds.key_path()):
            path.unlink()
        checks = self.check_rows([
            ("computer", "block", "use Linux, WSL 2 or macOS"), ("space", "block", "free at least 600 MB"),
            ("launcher", "block", "reinstall charmer"), ("binary", "block", "reinstall charmer"),
            ("claude", "block", "charmer claude"),
            ("trust", "info", "at launch, choose 'Yes, I trust this folder', then type /exit"),
            ("providers", "block", "charmer providers sign-in claude|chatgpt or charmer providers set-key <id>")])
        self.assertFalse({"lead", "profile"} & {c.id for c in checks})
        charmer.profiles.default_name.assert_not_called()
        self.assertEqual(doctor.status(checks), "blocked")
        self.assertIn("charmer doctor · Blocked", doctor.as_text(checks))

    def test_connected_provider_still_needs_a_lead_and_profile(self):
        creds.key_path().unlink()
        with catalog.edit_config() as config:
            config["providers"]["box"] = dict(name="Local", kind="openai", base_url="http://box.lan")
        charmer.profiles.default_name.return_value = None
        self.check_rows([("providers", "ok", None), ("lead", "block", "connect a lead model in Providers and models"),
                         ("profile", "block", "charmer profile default NAME")])

    def test_files(self):
        path = creds.key_path()
        path.chmod(0o644)
        self.check_rows([("private", "block", f"make {path} private, owned by you and not a link")])
        util.write_private(path, self.secret)
        self.check_rows([("unreadable", "block", "check the file permissions and format")])

    def test_never_send_a_token_to_a_foreign_port_or_old_gateway(self):
        self.listening.return_value = True
        self.check_rows([("port", "block", "change the port in Settings")])
        self.find.return_value = gateway.Gateway(7, "charmer2", gateway.binary())
        util.write_private(self.home / ".config/systemd/user/default.target.wants/charmer-gateway.service", "unit")
        self.check_rows([("unit", "attention", "systemctl --user disable charmer-gateway.service"),
                         ("old-gateway", "attention", "charmer gateway restart (between turns)")])
        self.served.assert_not_called()

    def test_running_gateway(self):
        restart = "charmer gateway restart (between turns)"
        self.find.return_value = gateway.Gateway(8, "ours", gateway.binary())
        self.check_rows([("token", "block", "charmer gateway restart --new-token")])
        util.write_private(gateway.token_path(), "a" * 64)
        self.served.side_effect = util.CharmerError("401 " + self.secret)
        self.check_rows([("auth", "block", restart)])
        self.served.side_effect = None
        self.check_rows([("running", "block", restart)])
        cat = catalog.load()
        settings = dict(self.config["settings"], token="a" * 64, server_id=self.config["server_id"])
        doc, tag = gateway.render(cat, creds.keys(), creds.connected(cat), settings)
        util.write_json(gateway.config_path(), doc)
        ids = {catalog.alias(s) for s in catalog.all_selectors(cat, cat.models)}
        self.served.return_value = ids | {tag}
        self.assertEqual(doctor.status(self.check_rows([("running", "ok", None)])), "ready")
        self.served.return_value = ids
        self.check_rows([("configuration", "attention", restart)])
        self.served.return_value = {tag}
        self.find.return_value = gateway.Gateway(8, "ours", self.home / "old")
        util.write_json(gateway.config_path(), dict(doc, extra=self.secret))
        self.check_rows([("configuration", "attention", restart), ("served", "attention", restart),
                         ("installed", "attention", restart)])

    def test_sessions_provider_and_discovery(self):
        util.write_private(util.data_dir() / "auth/claude-example.json", self.secret)
        charmer.discover.check_stored.return_value = "Could not verify\nthe saved catalog.\033"
        charmer.discover.saved.return_value = {"errors": {"mistral": "401"}}
        charmer.discover.release_available.return_value = "3.0.1"
        charmer.discover.news.return_value = [self.secret]
        charmer.sessions.every.return_value = [
            dict(id="s1", title=None, profile=None, lineup={"lead": self.secret}, lead=None),
            dict(id="s2", title="Work", profile="direct", lineup=None, lead="charmer-old"),
            dict(id="s3", title=None, profile=None, lineup={"lead": ["opus", "other"]}, lead=None)]
        checks = self.check_rows([
            ("consent", "info", None), ("listing", "attention", "charmer providers set-key mistral"),
            ("session", "attention", "charmer -r s2 --profile NAME"),
            ("catalog", "attention", "charmer models refresh; if this stays, remove ~/.local/state/charmer/catalog.json"),
            ("release", "info", "charmer update"),
            ("models", "info", "charmer models new")])
        charmer.discover.check_stored.assert_called_once_with()
        catalog_check = next(c for c in checks if c.id == "catalog")
        self.assertEqual(catalog_check.text, "Could not verify the saved catalog.")
        self.assertEqual([c.text for c in checks if c.id == "session"],
                         ["Session s1 lost its lead model.", "Session Work lost its lead model."])
        self.assertEqual(doctor.status(checks), "attention")
        self.assertIn("    fix: charmer models new", doctor.as_text(checks))
        charmer.profiles.evaluate.side_effect = util.CharmerError(self.secret)
        self.check_rows([("profile", "block", "charmer profile default NAME")])

    def test_listing_errors_name_the_provider_and_fix_for_its_route(self):
        with catalog.edit_config() as config:
            config["providers"]["box"] = dict(name="Local", kind="openai", base_url="http://box.lan/v1")
        for provider, mode, code, fix in (
            ("kimi", "key", "401", "charmer providers set-key kimi"),
            ("openai", "key", "403", "charmer providers set-key openai"),
            ("openai", "account", "401", "charmer providers sign-in chatgpt"),
            ("anthropic", "account", "403", "charmer providers sign-in claude"),
            ("box", "keyless", "401", "charmer models refresh"),
            ("mistral", "key", "404", "charmer models refresh"),
            ("mistral", "key", "unreachable", "charmer models refresh"),
        ):
            with catalog.edit_config() as config:
                if provider == "openai":
                    config["providers"]["openai"] = {"via": mode}
            with self.subTest(provider=provider, mode=mode, code=code), \
                    patch.object(creds, "connected", return_value={provider: mode}):
                charmer.discover.saved.return_value = {"errors": {provider: code}}
                checks = self.check_rows([("listing", "attention", fix)])
                name = catalog.load().providers[provider]["name"]
                detail = "reached" if code == "unreachable" else f"read (HTTP {code})"
                self.assertEqual(next(c.text for c in checks if c.id == "listing"), f"{name}: could not be {detail}")

    def test_policy_agents_proxy_and_user_settings(self):
        util.write_json(doctor.POLICY / "managed-settings.d/local.json", {"allowManagedHooksOnly": True})
        agent = Path.cwd() / ".claude/agents/example.md"
        util.write_private(agent, '---\nname: "cm-analyst"\n---\n'.encode() + b"caf\xe9")
        os.environ["https_proxy"] = self.secret
        util.write_json(self.user, {"model": "charmer-" + self.secret})
        self.check_rows([
            ("saved-model", "attention", 'remove the "model" line from ~/.claude/settings.json; press s in /model next time'),
            ("policy", "block", "ask your administrator about Claude Code policy"),
            ("agent", "block", f"rename the agent in {agent}"),
            ("proxy", "attention", "add 127.0.0.1,localhost,::1 to NO_PROXY")])
        os.environ["NO_PROXY"] = "localhost,::1,127.0.0.1"
        for key in ("apiKeyHelper", "disableAllHooks", "ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN", "MISTRAL_API_KEY"):
            setting = {key: True if key == "disableAllHooks" else self.secret}
            util.write_json(self.user, {"env": setting} if key.isupper() else setting)
            fix = "remove credentials, base URL, apiKeyHelper or disableAllHooks from ~/.claude/settings.json"
            checks = self.check_rows([("settings", "attention", fix)])
            self.assertNotIn("proxy", {c.id for c in checks})
