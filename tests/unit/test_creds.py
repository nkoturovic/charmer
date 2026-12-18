import hashlib
import os
import sys
import tempfile
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch

import charmer
from charmer import creds, util
from charmer.util import CharmerError


class Credentials(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, HOME=home))
        self.tty = self.enterContext(patch("os.isatty", return_value=True))
        self.config = {"settings": {"key_file": None}, "consents": {}}
        catalog = self.enterContext(patch.object(charmer, "catalog", Mock(), create=True))
        catalog.config.return_value = self.config
        catalog.edit_config.return_value = nullcontext(self.config)
        self.gateway = self.enterContext(patch.object(charmer, "gateway", Mock(), create=True))
        self.gateway.workdir.return_value = util.private_dir(util.state_dir() / "gateway")
        self.auth = util.private_dir(util.data_dir() / "auth")
        self.record = self.auth / "codex-one.json"

    def test_key_location_and_no_environment_fallback(self):
        self.assertEqual(creds.key_path(), util.config_dir() / "secrets/provider-keys.env")
        os.environ["TEST_KEY"] = "ignored"
        self.assertEqual(creds.keys(), {})
        self.config["settings"]["key_file"] = "~/other/keys"
        creds.set_key("TEST_KEY", "value")
        path = util.home() / "other/keys"
        self.assertEqual(creds.key_path(), path)
        self.config["settings"]["key_file"] = str(path)
        self.assertEqual(creds.keys(), {"TEST_KEY": "value"})
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertTrue(path.with_name("keys.lock").is_file())

    def test_key_file_is_locked_through_replacement(self):
        write = util.write_private

        def check_lock(path, data):
            with self.assertRaises(CharmerError), util.lock(f"{path}.lock", wait=0):
                self.fail("key file lock was free")
            write(path, data)

        with patch.object(util, "write_private", check_lock):
            creds.set_key("TEST_KEY", "value")
            creds.delete_key("TEST_KEY")
        self.assertEqual(creds.keys(), {})

    def test_preserve_lines_and_export_on_replace_append_delete(self):
        path = creds.key_path()
        other = "  # kept\r\n\nOTHER = 'aZ9._~+/=@:-'\n"
        util.write_private(path, other + 'export\tTEST_KEY = "first"\t\n# last')
        self.assertEqual(creds.keys(), {"TEST_KEY": "first", "OTHER": "aZ9._~+/=@:-"})
        inode = path.stat().st_ino
        creds.set_key("TEST_KEY", "next")
        self.assertNotEqual(inode, path.stat().st_ino)
        creds.set_key("NEW", "new")
        self.assertEqual(path.read_bytes(), (other + "export\tTEST_KEY=next\n# last\nNEW=new\n").encode())
        creds.delete_key("TEST_KEY")
        creds.delete_key("MISSING")
        self.assertEqual(path.read_bytes(), (other + "# last\nNEW=new\n").encode())
        self.assertEqual(self.gateway.apply.call_count, 3)

    def test_invalid_files_refused_without_exposing_or_overwriting_values(self):
        path = creds.key_path()
        for bad in (b"lower=marker", b" KEY=marker", b"KEY='marker\"", b"KEY=", b"KEY=marker # comment",
                    b"KEY=marker\nexport KEY=second", b"KEY=marker\xff"):
            with self.subTest(bad=bad):
                util.write_private(path, bad)
                with self.assertRaises(CharmerError) as error:
                    creds.keys()
                self.assertNotIn("marker", str(error.exception) + error.exception.fix)
                with self.assertRaises(CharmerError):
                    creds.set_key("KEY", "replacement")
                self.assertEqual(path.read_bytes(), bad)
        self.gateway.apply.assert_not_called()

    def test_reject_names_and_values_that_need_quoting(self):
        for value in ("", "marker space", "marker\nEXTRA=yes", "$marker", "'marker'", "marker#"):
            with self.assertRaises(CharmerError) as error:
                creds.set_key("KEY", value)
            self.assertNotIn("marker", str(error.exception) + error.exception.fix)
        with self.assertRaises(CharmerError):
            creds.set_key("A=B", "valid")
        self.assertFalse(creds.key_path().exists())

    def test_own_terminal_and_no_session_even_with_empty_markers(self):
        creds.require_human()
        for name in ("CLAUDECODE", "CHARMER_MANAGED_ID"):
            with patch.dict(os.environ, {name: ""}), self.assertRaises(CharmerError):
                creds.require_human()
        for terminal in (0, 1):
            self.tty.side_effect = lambda fd: fd == terminal
            with self.assertRaises(CharmerError):
                creds.set_key("KEY", "value")
            with self.assertRaises(CharmerError):
                creds.record_consent("claude")
        self.assertFalse(creds.key_path().exists())
        self.assertEqual(self.config["consents"], {})

    def test_consent_tracks_each_text_and_id(self):
        for pool, label in (("claude", "claude"), ("codex", "chatgpt")):
            entry = creds.consent(pool)
            text_id, text = entry["id"], entry["text"]
            self.assertEqual(text_id, f"{label}-account-personal-use/3")
            self.assertFalse(creds.consent_current(pool))
            creds.record_consent(pool)
            saved = self.config["consents"][pool]
            self.assertEqual(saved["sha256"], hashlib.sha256(text.encode()).hexdigest())
            self.assertRegex(saved["at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
            self.assertTrue(creds.consent_current(pool))
            for changed in (dict(entry, text=text + "!"), dict(entry, id=text_id + "1")):
                with patch.object(creds, "consent", return_value=changed):
                    self.assertFalse(creds.consent_current(pool))

    def test_only_regular_records_of_longest_matching_pool(self):
        for name in ("codex-z.json", "codex-alt-a.json", "codex-a.json", "codex.json", "codex2-a.json",
                     "codex-b.txt", "claude-a.json", "other-a.json"):
            (self.auth / name).touch()
        (self.auth / "codex-dir.json").mkdir()
        (self.auth / "codex-link.json").symlink_to("codex-z.json")
        with (patch.dict(creds._POOLS, {"other-account": "codex-alt"}),
              patch("pathlib.Path.open", side_effect=AssertionError("opened account record"))):
            self.assertEqual(creds.accounts("codex"), ["codex-a.json", "codex-z.json"])
            self.assertEqual(creds.accounts("claude"), ["claude-a.json"])
            self.assertEqual(creds.accounts("other"), [])

    def test_sign_in_needs_consent_human_and_clean_workdir(self):
        with self.assertRaisesRegex(CharmerError, "personal use"):
            creds.sign_in("codex")
        creds.record_consent("codex")
        with patch.dict(os.environ, CLAUDECODE="1"), self.assertRaises(CharmerError):
            creds.sign_in("codex")
        self.gateway.login_argv.assert_not_called()
        self.gateway.login_argv.side_effect = CharmerError("the gateway would load a .env file")
        with self.assertRaisesRegex(CharmerError, r"\.env"):
            creds.sign_in("codex")
        self.gateway.login_argv.assert_called_once_with("codex", False)
        self.gateway.apply.assert_not_called()

    def login(self, action, code=0):
        script = util.home() / "fake-login"
        script.write_text(f"#!{sys.executable}\nimport os\nfrom pathlib import Path\n"
                          "record = Path(os.environ['RECORD'])\nPath('ran').touch()\n"
                          f"{action}\nraise SystemExit({code})\n")
        script.chmod(0o700)
        self.gateway.login_argv.return_value = [str(script)]
        self.gateway.child_env.return_value = {"RECORD": str(self.record)}
        return creds.sign_in("codex", no_browser=True)

    def test_sign_in_uses_gateway_invocation_and_new_record_not_exit_code(self):
        creds.record_consent("codex")
        seen = []
        self.gateway.apply.side_effect = lambda: seen.append(creds.accounts("codex"))
        self.assertTrue(self.login("record.touch()", code=1))
        self.gateway.login_argv.assert_called_once_with("codex", True)
        self.assertTrue((self.gateway.workdir() / "ran").exists())
        self.assertEqual(seen, [[], [self.record.name]])
        self.assertFalse(self.login("record.with_name('claude-new.json').touch()"))
        self.assertFalse(self.login("record.unlink()"))

    def test_sign_in_detects_size_or_mtime_alone(self):
        creds.record_consent("codex")
        self.record.touch()
        self.assertTrue(self.login("os.utime(record, (1, 1))"))
        self.assertTrue(self.login("record.write_bytes(b'x')\nos.utime(record, (1, 1))"))
        self.assertFalse(self.login("pass"))

    def test_busy_and_cancelled_override_concurrent_changes(self):
        creds.record_consent("codex")
        with self.assertRaisesRegex(CharmerError, "port is busy"):
            self.login("record.touch()", 13)
        with self.assertRaises(KeyboardInterrupt):
            self.login("record.write_bytes(b'x')", 130)

    def test_sign_out_keeps_both_copies_and_other_pools(self):
        self.record.touch()
        (self.auth / "claude-one.json").touch()
        inode = self.record.stat().st_ino
        backup = self.auth.with_name("auth.signed-out.codex.20261218")
        backup.mkdir()

        def refresh():
            self.assertFalse(self.record.exists())
            self.record.write_bytes(b"x")

        self.gateway.apply.side_effect = refresh
        with patch.object(util, "now", return_value="2026-12-18T12:00:00Z"):
            self.assertEqual(creds.sign_out("codex"), 1)
        saved = backup.with_name(backup.name + ".2")
        self.assertEqual(saved.stat().st_mode & 0o777, 0o700)
        self.assertEqual((saved / self.record.name).stat().st_ino, inode)
        self.assertEqual((saved / (self.record.name + ".again")).stat().st_size, 1)
        self.assertEqual(creds.accounts("claude"), ["claude-one.json"])
        self.assertEqual(creds.sign_out("codex"), 0)
        self.gateway.apply.assert_called_once()

    def test_connected_honors_via_overrides_and_disabled_providers(self):
        self.record.touch()
        creds.set_key("USER_KEY", "value")
        cat = SimpleNamespace(providers={
            "signed": {"kind": "chatgpt-account"},
            "absent": {"kind": "claude-account", "key": {"name": "USER_KEY"}},
            "via-key": {"kind": "claude-account", "via": "key", "key": {"name": "USER_KEY"}},
            "no-fallback": {"kind": "chatgpt-account", "via": "key", "key": {"name": "OTHER"}},
            "override": {"kind": "claude-account", "via": "key", "key_name": "USER_KEY", "key": {"name": "OTHER"}},
            "api": {"kind": "anthropic", "key_name": "USER_KEY"},
            "missing": {"kind": "openai", "key_name": "OTHER"},
            "local": {"kind": "openai"},
            "off": {"kind": "openai", "disabled": True},
        })
        self.assertEqual(creds.connected(cat), {"signed": "account", "via-key": "key", "override": "key",
                                                "api": "key", "local": "keyless"})
