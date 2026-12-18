import curses
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from charmer import catalog, claude, creds, discover, doctor, gateway, launch, profiles, screens, sessions, tui, update, util
from tests.unit.test_tui import Window


class Screens(unittest.TestCase):
    def setUp(self):
        self.win = Window()
        self.ui = tui.Frame(self.win)
        self.enterContext(patch.object(tui, "_ui", self.ui))
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(util, "home", return_value=home))
        self.enterContext(patch.object(util, "processes", return_value=[]))
        self.verify = self.enterContext(patch.object(claude, "verify"))
        self.gateway = self.enterContext(patch.object(gateway, "status", return_value={"pid": None, "restart_pending": None}))
        self.apply = self.enterContext(patch.object(gateway, "apply"))
        self.enterContext(patch.object(gateway, "ensure", side_effect=AssertionError))
        self.enterContext(patch.object(gateway, "stop", side_effect=AssertionError))
        self.enterContext(patch.object(discover, "_get", side_effect=AssertionError))
        util.write_private(creds.key_path(), "MISTRAL_API_KEY=fixture\n")

    def play(self, *keys):
        self.win.feed(*keys)
        return screens.card(self.ui)

    def test_card_trust_notice_then_target_without_launching(self):
        with patch.object(launch, "perform") as perform, patch.object(launch, "trust_step") as trust:
            target = self.play("\t", curses.KEY_LEFT, "\n")
        self.assertEqual(target, launch.Target(profile="balanced", interactive=True))
        self.assertIn("2 of 7", self.win.frames[1][0])
        body = "\n".join(self.win.frames[0])
        for label in ("Lead", "Window", "not bound", "Review", "Folder", "trust"):
            self.assertIn(label, body)
        perform.assert_not_called()
        trust.assert_not_called()

    def test_missing_client_precedes_provider_connection(self):
        self.verify.side_effect = util.CharmerError("Get a copy.")
        with patch.object(claude, "_local", return_value=[]), patch.object(claude, "ensure") as ensure:
            with patch.object(creds, "connected", return_value={}):
                self.play("\n\nq")
        ensure.assert_called_once()
        self.assertIn("Blocked", self.win.frames[0][0])
        self.assertIn("[ Download ]", "".join(self.win.frames[2]))
        with patch.object(claude, "verify"), patch.object(creds, "connected", return_value={}):
            self.play("\nqq")
        self.assertIn("Providers and models", self.win.frames[-2][0])

    def test_import_notice_dismissal_and_update(self):
        with catalog.edit_config() as doc:
            doc["imported"] = {"from": "2.6.1", "summary": "Imported example"}
        with patch.object(discover, "release_available", return_value="3.1.0"):
            with patch.object(update, "apply", side_effect=lambda r, ask, progress: "Updated" if ask("Update?") else None):
                self.play("iu\nq")
        self.assertIn("Imported example", "".join(self.win.frames[0]))
        self.assertEqual(catalog.config()["imported"], {"from": "2.6.1"})
        self.assertIn("Updated", self.win.frames[-1][-2])

    def test_profile_copy_default_rename_remove(self):
        self.play("pnmine\n rnew\nx\nx yqq")
        self.assertNotIn("mine", profiles.names())
        self.assertNotIn("new", profiles.names())
        self.assertTrue(any("[ Remove ]" in "".join(f) for f in self.win.frames))
        self.assertEqual(catalog.config()["settings"]["default_profile"], None)

    def test_profile_editor_pick_unbind_save_and_discard_guard(self):
        self.play("emine\n\n", curses.KEY_RIGHT, "\nj\nx\x13q")
        doc = profiles.get("mine")
        self.assertNotIn("cm-analyst", doc["agents"])
        self.assertIn(":", doc["lead"])
        self.win.feed(curses.KEY_END, curses.KEY_HOME, "j\n\n\x03n\x1by")
        self.assertIsNone(screens._editor(self.ui, "mine"))
        self.assertEqual(profiles.get("mine"), doc)

    def test_direct_returns_a_lead_only(self):
        target = self.play("d/large\n\n")
        self.assertIn("mistral-large", target.lineup["lead"])
        self.assertNotIn("agents", target.lineup)
        self.assertTrue(target.interactive)

    def test_session_rename_lineup_details_fork_and_forget(self):
        rec = sessions.new(Path.cwd(), profile="direct")
        sessions.save(rec)
        target = self.play("s rWork\ne\nv\x1bn")
        self.assertEqual(target.action, "fork")
        self.assertEqual(target.session["title"], "Work")
        self.assertEqual(target.session["profile"], "balanced")
        self.assertTrue(any(rec["id"] in "".join(f) for f in self.win.frames))
        self.play("sxyqq")
        self.assertFalse(sessions.every())

    def test_unavailable_lead_offers_ready_profiles_without_writing(self):
        rec = sessions.new(Path.cwd(), lineup={"lead": "removed"})
        sessions.save(rec)
        target = self.play("s\n\n")
        self.assertEqual(target.action, "resume")
        self.assertEqual(target.session["profile"], "balanced")
        self.assertEqual(sessions.load(rec["id"]), rec)

    def test_consent_decline_does_not_sign_in_or_record(self):
        with patch.object(creds, "require_human") as guard, patch.object(creds, "sign_in") as signin:
            self.play("c\n\n\nqq")
        guard.assert_called_once()
        signin.assert_not_called()
        self.assertFalse(catalog.config()["consents"])
        self.assertTrue(any("[ I agree ]" in "".join(f) for f in self.win.frames))

    def test_masked_key_and_account_route(self):
        with patch.object(creds, "require_human"):
            self.play("c\n\t\neabc12\nqq")
        self.assertEqual(creds.connected(catalog.load())["anthropic"], "key")
        self.assertNotIn("abc12", "".join(self.win.writes))

    def test_own_endpoint_inline_validation_and_model_add(self):
        self.play("cn", curses.KEY_END, "\nlab\tLocal\t\t\x13http://localhost:19420/v1\x13",
                  "/Local\n\n\t\nsmall\n\nqq")
        self.assertEqual(catalog.load().models["small"]["provider"], "lab")
        self.assertTrue(any("URL cannot" in "".join(f) for f in self.win.frames))
        self.apply.assert_called()

    def test_refresh_test_and_add_detected_model(self):
        found = discover.Found("mistral", "future", "Future", 300000, ["high"])
        with patch.object(discover, "news", return_value=[found]), patch.object(discover, "refresh") as refresh:
            with patch.object(discover, "listing", return_value=[found]) as listing:
                self.play("cu/mistral\ntj\n\nqq")
        refresh.assert_called_once_with(force=True)
        self.assertEqual(listing.call_args.args[0], "mistral")
        self.assertEqual(catalog.load().models["future"]["context"], 300000)
        self.assertTrue(any("1 model listed" in "".join(f) for f in self.win.frames))

    def test_doctor_restart_interrupts_only_after_consent(self):
        sessions.save(sessions.new(Path.cwd(), profile="balanced"))
        self.gateway.return_value["pid"] = 321
        with patch.object(doctor, "run", return_value=[]), patch.object(sessions, "running", return_value=True):
            with patch.object(gateway, "restart") as restart:
                self.play("hug\t\t\n\ng\t\t\nyqq")
        restart.assert_called_once()

    def test_settings_retry_and_restart_notice(self):
        self.play("o\t\x7f\x7f\x7f\x7f\x7f9\x13876\x13q")
        self.assertEqual(catalog.config()["settings"]["port"], 9876)
        self.assertIn("Restart the gateway", self.win.frames[-1][-2])

    def test_line_fallback(self):
        sessions.save(sessions.new(Path.cwd(), profile="balanced"))
        with patch.object(tui, "_ui", None), patch.object(sys, "stdin", io.StringIO("\n1\n1\n")):
            with patch.object(sys, "stderr", io.StringIO()) as out:
                self.assertEqual(screens.card(None).profile, "balanced")
                self.assertEqual(screens.sessions(None).action, "resume")
                self.assertTrue(screens.direct(None).lineup["lead"])
        self.assertIn("Launch balanced? [Y/n]", out.getvalue())
