import curses
import io
import json
import sys
import tempfile
import time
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
        self.gateway = self.enterContext(patch.object(gateway, "status", return_value={
            "state": "stopped", "pid": None, "restart_pending": None}))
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
        self.assertIn("2 of 7", self.win.frames[1][1])
        body = "\n".join(self.win.frames[0])
        for label in ("Lead", "Window", "not bound", "Review", "Folder", "trust"):
            self.assertIn(label, body)
        perform.assert_not_called()
        trust.assert_not_called()

    def test_openai_card_keeps_state_and_signals_hidden_notes(self):
        self.verify.side_effect = util.CharmerError("Missing client")
        with patch.object(creds, "connected", return_value={"openai": "account"}):
            self.play(curses.KEY_END, (40, 124), "q")
        small, end, large = self.win.frames
        state = f"✗ Claude Code {claude.pin().version} is not installed yet · Enter gets it"
        self.assertEqual(small[-3], "  " + state)
        self.assertEqual(end[-3], "  " + state)
        self.assertIn("balanced · profile 1 of 7", small[1])
        self.assertIn("  No agent: designer (the lead does this work)", small)
        for note in ("Same-family review (openai)", "Claude Code will ask once to trust"):
            self.assertTrue(note in "\n".join(small) or "  ↓ more · ↑↓ scroll" in small)
            self.assertIn(note, "\n".join(end))
        text = " ".join(large)
        self.assertNotIn("cm-", text)
        self.assertEqual(text.lower().count("same-family review"), 1)
        self.assertIn("implementer-light checks itself (high stakes: reviewer-strong)", text)
        self.assertIn("implementer → reviewer (high stakes: reviewer-strong)", text)
        self.assertIn("implementer-strong, lead → reviewer-strong", text)
        for key in ("d direct", "h doctor", "o settings", "? help"):
            self.assertIn(key, large[-2])

    def test_moved_models_come_first_and_news_needs_no_attention(self):
        moved = {f"model-{i}": ["old", "new"] for i in range(8)}
        util.write_json(util.state_dir() / "refresh.json", {"moved": moved})
        with patch.object(creds, "connected", return_value={"openai": "account"}):
            self.play(curses.KEY_END, "q")
        first, last = self.win.frames
        self.assertEqual((first[3], first[-4]), ("  model-0 is now new (was old)", "  ↓ more · ↑↓ scroll"))
        self.assertEqual(last[-4], "  Claude Code will ask once to trust charmer's session folder.")
        self.assertIn("  Same-family review (openai)", last)
        self.assertEqual((first[-3], last[-3]), ("", ""))
        self.assertIn("✓ Ready", last[1])
        self.assertNotIn("moved", discover.saved())

    def test_attention_names_its_reason_above_the_keys(self):
        self.play("q")
        self.assertIn("! Attention", self.win.frames[-1][1])
        missing = "! 8 agents have no connected provider · c to connect one"
        self.assertEqual(self.win.frames[-1][-3], "  " + missing)
        self.gateway.return_value["restart_pending"] = "the installed gateway changed"
        restart = "! the installed gateway changed · h then g to restart"
        self.play((40, 124), "q")
        self.assertEqual(self.win.frames[-1][-3], "  " + restart)
        self.assertIn("  " + missing, self.win.frames[-1][:-3])
        profiles.save("mine", {"lead": "mistral-large", "agents": {"cm-reviewer": "sol", "cm-analyst": "mistral-nano"}})
        profiles.set_default("mine")
        self.gateway.return_value["restart_pending"] = None
        self.play("q")
        self.assertIn("! 1 agent has no connected provider", self.win.frames[-1][-3])
        self.verify.side_effect = util.CharmerError("Missing client")
        self.gateway.return_value["restart_pending"] = "the installed gateway changed"
        self.play("q")
        self.assertIn("✗ Blocked", self.win.frames[-1][1])
        self.assertIn("is not installed yet", self.win.frames[-1][-3])
        self.assertIn("  " + restart, self.win.frames[-1])

    def test_a_taken_gateway_port_blocks_the_card_and_enter_opens_settings(self):
        self.gateway.return_value["state"] = "foreign port"
        taken = "Another program uses port 18317 · stop it, or o to change the port"
        self.play("\n\x1b", "q")
        card, form, _ = self.win.frames
        self.assertIn("✗ Blocked", card[1])
        self.assertEqual(card[-3], "  ✗ " + taken)
        self.assertIn("Enter settings", card[-2])
        self.assertIn("· Settings", form[1])
        with patch.object(creds, "connected", return_value={}):
            self.play((40, 124), "q")  # What to do first stays on the line above the keys.
        self.assertIn("No provider is connected", self.win.frames[-1][-3])
        self.assertIn("  " + taken, self.win.frames[-1])

    def test_card_only_sends_disconnected_profiles_to_providers(self):
        with catalog.edit_config() as doc:
            doc["profiles"]["broken"] = {"lead": "removed"}
        self.play(curses.KEY_LEFT, "\nqq")
        self.assertIn("unknown model: removed · e edits this profile", self.win.frames[1][-3])
        self.assertIn("Edit broken", self.win.frames[2][1])
        with patch.object(creds, "connected", return_value={}):
            self.play("q")
        self.assertIn("No provider is connected · c opens Providers", self.win.frames[-1][-3])

    def test_action_file_errors_leave_the_current_screen_open(self):
        profiles.copy("balanced", "mine")
        profiles.set_default("mine")
        sessions.save(sessions.new(Path.cwd(), profile="mine"))
        for module, action, keys, title in (
            (screens, "_settings", "oq", "mine · profile"),
            (profiles, "set_default", "p qq", "Profiles"),
            (profiles, "save", "e\x13qq", "Edit mine"),
            (sessions, "forget", "sxyqq", "Sessions"),
            (discover, "listing", "c/mistral\ntqq", "Providers and models"),
        ):
            failure = OSError(13, "Permission denied", "file\x1bname")
            with self.subTest(action=action), patch.object(module, action, side_effect=failure):
                self.win.frames.clear()
                self.assertIsNone(self.play(keys))
                frame = next(f for f in self.win.frames if f[-3] == "  ✗ Permission denied: filename")
                self.assertIn(title, frame[1])
                if action == "_settings":
                    self.assertIn("! Attention", frame[1])

    def test_missing_client_precedes_provider_connection(self):
        self.verify.side_effect = util.CharmerError("Get a copy.")
        with patch.object(claude, "_local", return_value=[]), patch.object(claude, "ensure") as ensure:
            with patch.object(creds, "connected", return_value={}):
                self.play("\n\nq")
        ensure.assert_called_once()
        self.assertIn("Blocked", self.win.frames[0][1])
        self.assertIn("[ Download ]", "".join(self.win.frames[2]))
        with patch.object(claude, "verify"), patch.object(creds, "connected", return_value={}):
            self.play("\nqq")
        self.assertIn("Providers and models", self.win.frames[-2][1])

    def test_import_notice_dismissal_and_update(self):
        with catalog.edit_config() as doc:
            doc["imported"] = {"from": "2.6.1", "summary": "Imported example"}
        with patch.object(discover, "release_available", return_value="3.1.0"):
            with patch.object(update, "apply", side_effect=lambda r, ask, progress: "Updated" if ask("Update?") else None):
                self.assertIsNone(self.play("iunq"))
                self.assertEqual(self.play("u\n"), "Updated")  # and the old version does not stay on screen
        self.assertIn("Imported example", "".join(self.win.frames[0]))
        self.assertEqual(catalog.config()["imported"], {"from": "2.6.1"})

    def test_ctrl_c_cancels_an_update_only_until_the_new_version_is_in_place(self):
        with patch.object(discover, "release_available", return_value="9.0.0"), patch.object(update, "installed") as installed:
            with patch.object(update, "_install", side_effect=KeyboardInterrupt):
                installed.return_value.version = "3.1.1"
                self.assertIsNone(self.play("uq"))
                self.assertEqual(self.win.frames[-1][-3], "  ✗ cancelled")
                installed.return_value.version = "9.0.0"
                self.assertIn("Updated to 9.0.0.", self.play("u"))  # Not back to the old card.

    def test_only_a_newer_version_has_a_key(self):
        for name, version in (("current", "3.2.0"), ("previous", "3.1.1")):
            util.write_json(util.install_root() / name / "MANIFEST.json", {"version": version, "target": "test"})
        self.assertEqual(update.installed().previous, "3.1.1")
        with patch.object(update, "rollback", side_effect=AssertionError):
            self.play("?\x1buq")
        self.assertNotIn("go back to", "\n".join(sum(self.win.frames, [])))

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

    def test_editor_repairs_choices_that_are_no_longer_offered(self):
        with catalog.edit_config() as doc:
            doc["profiles"]["mine"] = {"lead": "mistral-large:turbo", "explore": "none", "compact_percent": 72}
        self.win.feed("\n", curses.KEY_RIGHT, "\n", *(["j"] * 10), "\n", *(["j"] * 4), "\n\n\n\x13")
        self.assertEqual(screens._editor(self.ui, "mine"), "mine")
        picker = "\n".join(next(f for f in self.win.frames if f[1].endswith(" · lead")))
        self.assertRegex(picker, r"› mistral \(api\)\s+Mistral Large .* high")  # the default, not the lost effort
        doc = profiles.get("mine")
        self.assertEqual((doc["lead"], doc["explore"], doc["compact_percent"]), ("mistral-large:ultracode", "native", 65))
        self.win.feed("\n")
        self.assertEqual(screens._picker(self.ui, "cm-analyst", "analyst", "mistral-nano:ultracode"), "mistral-nano:high")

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

    def test_sessions_show_local_time_and_the_end_of_the_folder(self):
        rec = sessions.new("/home/you/some/very/deep/place/my-app", profile="direct")
        sessions.save(dict(rec, title="Fix the flaky gateway test", last_used="2026-12-21T23:30:00Z"))
        with patch.dict("os.environ", TZ="Asia/Tokyo"):
            time.tzset()
            self.addCleanup(time.tzset)
            self.play("sqq")
        row = self.win.frames[1][4]
        for text in ("Fix the flaky gateway test", "my-app", "2026-12-22 08:30"):
            self.assertIn(text, row)

    def test_sessions_with_a_damaged_time_or_in_the_root_folder_are_listed(self):
        for stamp in ("yesterday", "", None, 5, "9999-12-31T23:59:59Z", "missing"):
            rec = dict(sessions.new("/", profile="direct"), last_used=stamp)
            if stamp == "missing":
                del rec["last_used"]
            sessions.save(rec)
        with patch.dict("os.environ", TZ="Asia/Tokyo"):
            time.tzset()
            self.addCleanup(time.tzset)
            self.play("sqq")
        for row in self.win.frames[1][4:10]:
            self.assertRegex(row, r"direct +/ +unknown$")

    def test_session_preferences_details_and_role_names(self):
        rec = sessions.new(Path.cwd(), lineup={"lead": ["opus", "astra"]})
        sessions.save(rec)
        self.play("sv\x1be", curses.KEY_END, "\nqqq")
        self.assertIn("opus, then astra", "\n".join(self.win.frames[1]))
        details = "\n".join(self.win.frames[2])
        self.assertIn(f"Claude Code session ID: {rec['runtime_id']}", details)
        self.assertIn("Folder:", details)
        roles = "\n".join(next(f for f in self.win.frames if "Choose an agent" in f[1]))
        self.assertIn("implementer-light", roles)
        self.assertNotIn("cm-", roles)

    def test_session_lead_change(self):
        rec = sessions.new(Path.cwd(), lineup={"lead": "mistral-large:medium"}, no_subagents=True)
        rec["lead"] = "charmer-mistral-nano-high[1m]"
        sessions.save(rec)
        self.play("se", curses.KEY_END, "\n/flash\n\nqq")
        picker = "\n".join(next(f for f in self.win.frames if "Choose a lead" in f[1]))
        self.assertRegex(picker, r"mistral-large\s+[\d,]+\s+medium")  # opens on the session's lead and effort
        saved = sessions.load(rec["id"])
        self.assertEqual((saved["lineup"], saved["lead"], saved["no_subagents"]), ({"agents": {}, "lead": "mistral-flash:high"}, None, True))
        self.play("se\nqq")
        saved = sessions.load(rec["id"])
        self.assertEqual((saved["profile"], saved["lineup"], saved["no_subagents"]), ("balanced", None, False))

    def test_the_next_lineup_is_not_a_profile_renamed_or_removed_meanwhile(self):
        rec = sessions.new(Path.cwd(), profile="direct")
        sessions.save(rec)
        choose = tui.choose
        for change, args in ((profiles.rename, ("mine", "work")), (profiles.remove, ("mine",))):
            profiles.save("mine", {"lead": "mistral-large"})

            def late(title, rows, *rest):
                pick = choose(title, rows, *rest)
                change(*args)
                return pick

            with self.subTest(change=change), patch.object(tui, "choose", late):
                self.play("se/mine\n\nqq")
                self.assertIn("unknown profile: mine", self.win.frames[-2][-3])
                self.assertEqual(sessions.load(rec["id"]), rec)

    def test_unavailable_lead_offers_ready_profiles_without_writing(self):
        rec = sessions.new(Path.cwd(), lineup={"lead": "removed"}, no_subagents=True)
        sessions.save(rec)
        target = self.play("s\n\n")
        self.assertEqual(target.action, "resume")
        self.assertEqual((target.session["profile"], target.session["no_subagents"]), ("balanced", False))
        self.assertEqual(sessions.load(rec["id"]), rec)

    def test_user_wording_and_unwrapped_consent_paragraphs(self):
        data = Path(screens.__file__).parent / "data"
        prompt = (data / "prompts/cm-lead.md").read_text()
        self.assertNotIn("operator", prompt)
        for account, consent in util.read_json(data / "texts.json")["consent"].items():
            self.assertEqual(consent["id"], f"{account}-account-personal-use/3")
            paragraphs = consent["text"].split("\n\n")
            self.assertGreater(len(paragraphs), 1)
            for paragraph in paragraphs:
                self.assertNotIn("\n", paragraph)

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
        with patch.object(discover, "listing", return_value=[discover.Found("lab", "small"), discover.Found("lab", "big")]):
            self.play("cn", curses.KEY_END, "\nlab\tLocal\t\t\x13http://localhost:19420/v1\x13", "/small\n\n\nqq")
        self.assertEqual(catalog.load().models["small"]["provider"], "lab")  # straight on from the new server
        self.assertTrue(any("URL cannot" in "".join(f) for f in self.win.frames))
        form = "\n".join(next(f for f in self.win.frames if "LAB_API_KEY" in "".join(f)))
        for hint in ("API the server understands", "independent reviewer", "Name in the key file"):
            self.assertIn(hint, form)
        self.apply.assert_called()
        self.win.frames.clear()
        self.play("cn", curses.KEY_END, "\nbox\tBox\t\thttps://box.example/v1\t\t \x13", "qq")
        self.assertIn("✓ Saved box. Press Enter to connect it.", self.win.frames[-2][-3])
        self.assertIn("› Box ", "\n".join(self.win.frames[-2]))  # and the cursor is on it
        with patch.object(discover, "listing", side_effect=KeyboardInterrupt):
            self.play("cn", curses.KEY_END, "\nslow\tSlow\t\thttp://slow.lan/v1\x13", "qq")
        self.assertEqual(self.win.frames[-2][-3], "  ✗ cancelled")
        self.assertIn("› Slow ", "\n".join(self.win.frames[-2]))

    def test_own_endpoint_key_name_tracks_id_until_edited(self):
        self.play("cn", curses.KEY_END, "\nmy-lab\t\t\t\t\t\t_2", *([curses.KEY_BTAB] * 6), "x\x1byqq")
        form = "\n".join(self.win.frames[-4])
        self.assertIn("my-labx", form)
        self.assertIn("MY_LAB_API_KEY_2", form)

    def test_add_model_short_name_and_efforts_error(self):
        found = discover.Found("mistral", "future", "Future", 300000, ["ultracode"])
        self.win.feed(curses.KEY_LEFT, "\n\x13\x1b")
        screens._model_form(self.ui, catalog.load(), "mistral", found)
        self.assertIn("Short name: future", "\n".join(self.win.frames[0]))
        form = self.win.frames[-1]
        self.assertTrue(form[3].startswith("  Short name"))
        self.assertTrue(form[9].startswith("  Efforts"))
        self.assertIn("! list the model's effort names", form[10])

    def test_a_name_collision_keeps_the_form_and_what_was_typed(self):
        with catalog.edit_config() as doc:
            doc["providers"]["lab"] = dict(name="Lab", kind="openai", base_url="https://a.example/v1", key_name="LAB_KEY")
        erase = [curses.KEY_DC] * 12
        with patch.object(creds, "require_human"), patch.object(creds, "set_key") as set_key:
            self.win.feed(curses.KEY_END, "\nbox\tBox\t\thttps://b.example/v1\t\t \t", curses.KEY_HOME, *erase, "LAB_KEY\tabc12\x13",
                          curses.KEY_HOME, *erase, "BOX_KEY\x13")
            self.assertIn("Saved box", screens._provider_form(self.ui, catalog.load()))
        self.assertTrue(any("! key LAB_KEY already belongs to lab" in "\n".join(f) for f in self.win.frames))
        self.assertEqual(catalog.load().providers["box"]["base_url"], "https://b.example/v1")
        set_key.assert_called_once_with("BOX_KEY", "abc12")
        found = discover.Found("mistral", "future", "Future", 300000, ["high"])
        self.win.feed(curses.KEY_LEFT, "\n", curses.KEY_HOME, *erase, "sol\tMine\x13", curses.KEY_HOME, *erase, "mine\x13")
        self.assertEqual(screens._model_form(self.ui, catalog.load(), "mistral", found), "✓ Added mine")
        self.assertTrue(any("! model name already in use" in "\n".join(f) for f in self.win.frames))
        self.assertEqual(catalog.load().models["mine"]["name"], "FutureMine")
        # The model is saved by now, so trying again would only say that it exists.
        self.apply.side_effect = util.CharmerError("the running gateway did not take the change")
        self.win.feed(curses.KEY_LEFT, "\n", curses.KEY_HOME, *erase, "other\x13")
        with self.assertRaisesRegex(util.CharmerError, "did not take"):
            screens._model_form(self.ui, catalog.load(), "mistral", discover.Found("mistral", "other"))

    def test_leaving_a_changed_form_asks_first(self):
        self.win.feed("\x1b", "o\t1\x1bn\x7f\x1b", "o\t1\x1byq")
        screens._settings(self.ui)  # unchanged: leaves at once
        self.win.frames.clear()
        screens.card(self.ui)
        asked = [f for f in self.win.frames if "Leave without saving?" in "\n".join(f)]
        self.assertEqual(len(asked), 2)
        self.assertEqual(catalog.config()["settings"]["port"], 18317)

    def test_refresh_test_and_add_detected_model(self):
        found = discover.Found("mistral", "future", "Future", 300000, ["high"], found="2026-12-21T00:00:00Z")
        with patch.object(discover, "news", return_value=[found]):
            with patch.object(discover, "refresh", return_value={"errors": {}}) as refresh:
                with patch.object(discover, "listing", return_value=[found]) as listing:
                    self.play("cu/mistral\nta\n\nqq")
        self.assertTrue(refresh.call_args.kwargs["force"])
        self.assertIn("✓ Checked: no new models.", self.win.writes)
        self.assertEqual(listing.call_args.args[0], "mistral")
        self.assertEqual(catalog.load().models["future"]["context"], 300000)
        self.assertIn("✓ Mistral AI: connected, 1 model listed", self.win.writes)

    def test_every_key_means_the_same_on_a_provider_and_on_its_models(self):
        with catalog.edit_config() as doc:
            doc["models"]["own"] = dict(name="Own Model", provider="mistral", wire="own", context=200000)
        with patch.object(discover, "listing", return_value=[]):
            for row in ("Mistral AI", "Mistral 5 Nano", "Own Model"):
                for key, title in (("a", "· Mistral AI · Add model"), ("n", "· Add a provider")):
                    with self.subTest(row=row, key=key):
                        self.win.frames.clear()
                        self.play(f"c/{row}\n{key}", "qqq")
                        self.assertIn(title, self.win.frames[-3][1])
            self.play("c/kimi\naqq")
        self.assertIn("! Connect Kimi first. Press Enter on it.", self.win.frames[-2][-3])
        self.assertIn("Enter open · a add model · n new provider · e edit · x remove · ? help", self.win.frames[-2][-2])
        with patch.object(creds, "connected", return_value={}):
            self.play("cqq")
        self.assertIn("Enter connect · a add model", self.win.frames[-2][-2])

    def test_model_list_adds_a_listed_a_typed_and_no_added_model(self):
        listed = [discover.Found("mistral", "mistral-5-nano", "Nano"), discover.Found("mistral", "tiny", "Tiny", 64000, [])]
        with patch.object(discover, "listing", return_value=listed):
            self.play("c/mistral ai\na\n/tiny", curses.KEY_DOWN, "\n\n", "a/preview-9\nn\n\nqq")
        text = "\n".join(sum(self.win.frames, []))
        self.assertRegex(text, r"Nano\s+added\s+mistral-5-nano")
        self.assertIn("! This model is already added.", text)
        self.assertIn("A guess, as the provider does not say: context, efforts.", text)
        models = catalog.load().models
        self.assertEqual((models["tiny"]["context"], models["tiny"]["lead"]), (64000, False))
        self.assertEqual(models["preview-9"]["wire"], "preview-9")

    def test_an_account_offers_the_current_list_and_the_last_one_offline(self):
        util.write_json(util.home() / "share/charmer/gateway-models.json", {})
        saved = {"claude": [{"id": "claude-older"}], "codex-pro": []}
        util.write_json(util.state_dir() / "refresh.json", {"registry": saved})
        fetched = json.dumps({"claude": [{"id": "claude-fresh"}, {"id": "claude-other"}]}).encode()
        self.enterContext(patch.object(gateway, "binary", return_value=util.home() / "libexec/charmer/proxy"))
        with patch.object(creds, "connected", return_value={"anthropic": "account"}):
            with patch.object(discover, "_get", return_value=fetched):
                self.play("c/anthropic\na", "\n\n", "qq")
                self.play("c/anthropic\na", "j\n", curses.KEY_LEFT, "\n\x13", "qq")  # Edit first, then save.
            for name in ("claude-fresh", "claude-other"):
                self.assertTrue(any(f"✓ Added {name}" in f[-3] for f in self.win.frames), name)
            self.win.frames.clear()
            with patch.object(discover, "_get", side_effect=util.CharmerError("offline")) as get:
                self.play("c/anthropic\na", "\n\n", "qq")
            get.assert_called_once()
        shown = next(f for f in self.win.frames if "Add model" in f[1])
        self.assertIn("  ! The list could not be reached. This one is from the last check.", shown)
        self.assertNotIn("claude-fresh", "\n".join(shown))
        self.assertTrue(any("✓ Added claude-older" in f[-3] for f in self.win.frames))

    def test_add_model_drops_its_message_after_the_next_key(self):
        with patch.object(discover, "listing", return_value=[discover.Found("mistral", "mistral-5-nano", "Nano")]):
            self.play("c/mistral ai\na\nn\x1b", "qqq")
        added = [("already added" in f[-3]) for f in self.win.frames if "Add model" in f[1]]
        self.assertEqual(added, [False, True, True, False])  # shown until a key asks for something else

    def test_new_models_are_announced_once_and_stay_reachable_offline(self):
        now = util.now()
        rows = [dict(provider=p, id=i, name=i, context=None, efforts=None, target=None, found=now)
                for p, i in (("mistral", "one"), ("mistral", "two"), ("kimi", "hidden"))]
        util.write_json(util.state_dir() / "refresh.json", {"at": now, "new": rows})
        self.play((40, 124), "c", "qq")
        card, providers, after = self.win.frames[-3:]
        self.assertIn("  2 new models · c to see them", card)  # not the one of a provider that is not connected
        self.assertRegex(next(line for line in providers if "›" in line), r"› Mistral AI\s+key\s+2 new: one, two$")
        self.assertNotIn("new model", "\n".join(after))
        error = util.CharmerError("offline")
        with patch.object(discover, "listing", side_effect=error):
            self.play("c/mistral ai\na", "qqq")
        frame = self.win.frames[-3]
        self.assertIn("  ! The list could not be reached.", frame)
        self.assertRegex("\n".join(frame), rf"› one\s+new {now[:10]}\s+one\n\s+two")

    def test_refresh_progress_and_failures(self):
        state = {}

        def refresh(*, force, progress):
            self.assertTrue(force)
            progress("mistral", 2, 4)
            state["errors"] = {"kimi": "401"}
            return state

        with patch.object(discover, "saved", return_value=state), patch.object(discover, "refresh", refresh):
            self.play("cuqq")
        self.assertIn("Checking mistral, 2 of 4 · Ctrl-C cancels", self.win.writes)
        row = self.win.frames[-2]
        self.assertIn("! kimi could not be read (HTTP 401) · charmer providers set-key kimi", row[-3])
        self.assertIn("could not be read (HTTP 401)", next(line for line in row if "Kimi" in line))
        self.assertNotIn("✓ Checked", "".join(self.win.writes))

    def test_ctrl_c_stops_a_wait_and_not_charmer(self):
        with patch.object(discover, "refresh", side_effect=KeyboardInterrupt), patch.object(discover, "listing", side_effect=KeyboardInterrupt):
            for keys in ("cuqq", "c/mistral\ntqq"):
                self.win.frames.clear()
                self.play(keys)
                self.assertIn("  ✗ cancelled", [f[-3] for f in self.win.frames])
                self.assertIn("balanced · profile", self.win.frames[-1][1])
        with self.assertRaises(KeyboardInterrupt):
            self.play("c\x03")

    def test_multiple_refresh_failures_keep_update_sentences_and_give_fixes(self):
        with catalog.edit_config() as config:
            config["providers"]["box"] = dict(name="Local", kind="openai", base_url="http://box.lan/v1")
        errors = {"openai": "403", "box": "401", "kimi": "404", "mistral": "unreachable", "catalog": "could not check catalog"}
        with patch.object(discover, "refresh", return_value={"errors": errors}):
            self.play("cu\nqq")
        dialog = next(f for f in self.win.frames if "[ Close ]" in "".join(f))
        report = " ".join(line.strip(" │") for line in dialog)
        for text in ("HTTP 403", "charmer providers sign-in chatgpt", "box could not be read (HTTP 401) · u to retry",
                     "HTTP 404", "u to retry", "mistral could not be reached", "could not check catalog"):
            self.assertIn(text, report)
        self.assertNotIn("set-key box", report)

    def test_provider_test_distinguishes_credentials_from_reachability(self):
        with catalog.edit_config() as config:
            config["providers"] = {
                "local": dict(name="Local", kind="openai", base_url="http://localhost:19420/v1"),
                "remote": dict(name="Remote", kind="openai", base_url="https://example.com", key_name="MY_KEY"),
            }
        cat = catalog.load()
        with patch.object(discover, "listing", return_value=[]) as listing:
            for pid, mode, text in (("openai", "account", "signed in; not checked (its model list does not use the sign-in)"),
                                    ("anthropic", "account", "signed in; not checked (its model list does not use the sign-in)"),
                                    ("qwen", "key", "key set; not checked (it has no model list)"),
                                    ("openrouter", "key", "key set; not checked (its model list does not use the key)")):
                result = screens._provider_action(self.ui, "t", cat, pid, mode, None)
                self.assertIn(text, result)
            listing.assert_not_called()
            result = screens._provider_action(self.ui, "t", cat, "local", "keyless", None)
            self.assertEqual(result, "✓ Local: reachable, 0 models listed (no key needed)")
            listing.assert_called_once_with("local", cat)
            result = screens._provider_action(self.ui, "t", cat, "remote", "key", None)
            self.assertEqual(result, "✓ Remote: connected, 0 models listed")
            listing.assert_called_with("remote", cat)

    def test_provider_and_model_details_show_url_key_name_and_family(self):
        with catalog.edit_config() as config:
            config["providers"]["openai"] = {"via": "key"}
            config["providers"]["box"] = dict(name="Local", kind="openai", base_url="http://box.lan/v1")
        cat = catalog.load()
        for pid, mode, present, absent in (
            ("openai", "key", ("https://api.openai.com/v1", "Key name: PLATFORM_OPENAI_API_KEY"), ()),
            ("anthropic", "account", ("account",), ("Key name:",)),
            ("box", "keyless", ("http://box.lan/v1",), ("Key name:",)),
        ):
            self.win.frames.clear()
            self.win.feed("\n")
            screens._provider_action(self.ui, "Enter", cat, pid, mode, None)
            body = "\n".join(self.win.frames[-1])
            for text in present:
                self.assertIn(text, body)
            for text in absent:
                self.assertNotIn(text, body)
        self.win.frames.clear()
        self.play("c/mistral\nj\n\nqq")
        self.assertTrue(any("Family: mistral" in "\n".join(f) for f in self.win.frames))

    def test_billing_tags_on_card_picker_and_session_details(self):
        with catalog.edit_config() as doc:
            doc["providers"]["box"] = dict(name="Local", kind="openai", base_url="http://box.lan/v1")
            doc["models"]["box-m"] = dict(name="Box Model", provider="box", wire="box-m", context=200000, lead=True)
            doc["profiles"]["mix"] = {
                "lead": "opus",
                "agents": {"cm-analyst": "kimi-code", "cm-explorer": "box-m", "cm-reviewer": "or-gemini-neon"},
            }
            doc["settings"]["default_profile"] = "mix"
        sessions.save(sessions.new(Path.cwd(), profile="mix"))
        connected = {"anthropic": "account", "kimi": "key", "openrouter": "key", "box": "keyless"}
        with patch.object(creds, "connected", return_value=connected):
            self.play("sv\x1b\x1b", "d\x1b", "q")
        card = self.win.frames[0]
        details = next(f for f in self.win.frames if "Next resume:" in "\n".join(f))
        picker = "\n".join(next(f for f in self.win.frames if "Direct" in f[1]))
        pairs = (
            ("Lead", "anthropic (sub)"),
            ("analyst", "kimi (plan)"),
            ("explorer", "box (local)"),
            ("reviewer", "openrouter (api)"),
        )
        for role, tag in pairs:
            self.assertTrue(any(role in line and tag in line for line in card), (role, tag, card))
            self.assertTrue(any(role in line and tag in line for line in details), (role, tag, details))
            self.assertIn(tag, picker)

    def test_doctor_restart_interrupts_only_after_consent(self):
        sessions.save(sessions.new(Path.cwd(), profile="balanced"))
        self.gateway.return_value.update(pid=321, state="running", served=0)
        with patch.object(doctor, "run", return_value=[]), patch.object(sessions, "running", return_value=True):
            with patch.object(gateway, "restart") as restart:
                self.play("hug\t\t\n\ng\t\t\nyqq")
        restart.assert_called_once()
        dialog = "\n".join(next(f for f in self.win.frames if "[ Show log ]" in "".join(f)))
        self.assertIn("Status: running", dialog)
        self.assertIn("Process ID: 321", dialog)
        self.assertNotIn("Served:", dialog)
        with patch.object(gateway, "logs", return_value="\n".join(f"line {i}" for i in range(100))):
            self.win.feed("\t\t\t\nq")
            screens._gateway(self.ui)
        self.assertIn("  line 99", self.win.frames[-1])

    def test_settings_retry_and_restart_notice(self):
        with patch.object(gateway, "find", return_value=gateway.Gateway(321, "ours", "proxy")):
            self.play("o", *(["\t"] * 5), "\x7f\x7f50\x13\x1by", "o\t\x7f\x7f\x7f\x7f\x7f9\x13876\x13q")
        self.assertTrue(any("! compact_percent must be a whole number from 60 to 95" in "\n".join(f) for f in self.win.frames))
        self.assertEqual(catalog.config()["settings"]["port"], 9876)
        self.assertIn("Restart the gateway", self.win.frames[-1][-3])
        self.play("o\t\x7f7\x13q")  # A gateway that is not running starts on the new port.
        self.assertIn("✓ Settings saved.", self.win.frames[-1][-3])
        self.apply.assert_not_called()
        self.play("o\t\thttp://localhost:8080\x13q")
        self.assertIn("✓ Settings saved.", self.win.frames[-1][-3])
        self.apply.assert_called_once_with()
        self.play("o\t\t\t~/other.env\x13yq")
        self.assertEqual(self.apply.call_count, 2)
        self.play("o\t\t\t\t", *([curses.KEY_BACKSPACE] * 6), "400,000\x13q")
        self.assertEqual((catalog.config()["settings"]["window_ceiling"], self.apply.call_count), (400000, 2))

    def test_settings_never_take_a_key_file_that_would_end_charmer(self):
        folder = util.home() / "keys"
        for name, data in (("broken/file", b""), ("text", b"not a key\n"), ("binary", b"A_KEY=\xff\n")):
            util.write_private(folder / name, data)
        saved = catalog.config()
        for name, reason in (("broken", "Is a directory"), ("text/below", "Not a directory"), ("text", "invalid key file entry"),
                             ("binary", "not valid UTF-8")):
            with self.subTest(name=name):
                self.win.frames.clear()
                self.play(f"o\t\t\t{folder / name}\t\t\t\x7f3\x13", "\x1by", "q")
                form = next(f for f in self.win.frames if any(reason in line for line in f))
                self.assertIn("· Settings", form[1])  # Everything typed is still there to correct.
                self.assertTrue(form[9].startswith("  Key file") and form[9].endswith(name), form[9])
                self.assertRegex(form[10], "^    ! .*" + reason)
                self.assertRegex("\n".join(form), r"Review rounds +3\n")
                self.assertEqual(catalog.config(), saved)
                self.assertIn("balanced · profile", self.win.frames[-1][1])
        self.apply.assert_not_called()

    def test_settings_ask_before_a_key_file_disconnects_a_provider(self):
        missing, other, same = (util.home() / name for name in ("missing.env", "other.env", "same.env"))
        util.write_private(other, "KIMI_CLAUDE_API_KEY=fixture\n")
        util.write_private(same, "MISTRAL_API_KEY=fixture\n")
        for path, reason in ((missing, "missing.env does not exist yet."), (other, "other.env lacks keys in use.")):
            self.win.frames.clear()
            self.play(f"o\t\t\t{path}\t\t\t\x7f9\x13\x7f2\x13", "n\x1by", "q")
            text = ["".join(line.strip(" │") for line in f).replace(" ", "") for f in self.win.frames]  # Any path wraps.
            question = f"{reason} This disconnects Mistral AI. Use it anyway?".replace(" ", "")
            self.assertTrue(any(question in frame for frame in text), text)
            self.assertTrue(any("!review_roundsmust" in frame for frame in text))
            self.assertIn(path.name, self.win.frames[-3][9])  # Cancel goes back to the form, and what was wrong is corrected.
            self.assertNotIn("! ", "\n".join(self.win.frames[-3]))
            self.assertIsNone(catalog.config()["settings"]["key_file"])
        self.play(f"o\t\t\t{same}\x13", "q")  # Nothing is lost, so there is nothing to ask.
        self.assertEqual(catalog.config()["settings"]["key_file"], str(same))
        self.play("o\t\t\t", *([curses.KEY_BACKSPACE] * len(str(same))), f"{missing}\x13y", "q")
        self.assertEqual(creds.connected(catalog.load()), {})
        self.play("o\t\t\t", *([curses.KEY_BACKSPACE] * len(str(missing))), "~/new.env\x13", "q")
        self.assertEqual(catalog.config()["settings"]["key_file"], "~/new.env")

    def test_settings_hints_fit_the_smallest_window(self):
        self.play("oqqqq", "\x1b", "yq")
        form = "\n".join(next(f for f in self.win.frames if "· Settings" in f[1]))
        self.assertIn("like MY_API_KEY", form)
        self.assertNotIn("…", form)
        self.assertIn("Space toggle", form)

    def test_card_help_fit_and_long_effort_separation(self):
        with catalog.edit_config() as doc:
            doc["models"]["custom-long"] = dict(
                name="Custom", provider="mistral", wire="custom-long", context=200000,
                efforts=["extra-high"], default_effort="extra-high", lead=True,
            )
            doc["profiles"]["long"] = {"lead": "custom-long", "agents": {"cm-analyst": "custom-long:extra-high"}}
            doc["settings"]["default_profile"] = "long"
        self.play("?\x1bq")
        self.assertIn("extra-high mistral (api)", "\n".join(self.win.frames[0]))
        self.assertNotIn("↓ more", "\n".join(self.win.frames[1]))

    def test_line_fallback(self):
        sessions.save(sessions.new(Path.cwd(), profile="balanced"))
        with patch.object(tui, "_ui", None), patch.object(sys, "stdin", io.StringIO("\n1\n1\n")):
            with patch.object(sys, "stderr", io.StringIO()) as out:
                self.assertEqual(screens.card(None).profile, "balanced")
                self.assertEqual(screens.sessions(None).action, "resume")
                lead = screens.direct(None).lineup["lead"]
        self.assertIn("Launch balanced? [Y/n]", out.getvalue())
        self.assertIn("Resume a session\n1. ", out.getvalue())
        self.assertIn(f"Direct\n1. {lead} · ", out.getvalue())

    def test_line_screens_cancel_on_eof_and_explain_empty_lists(self):
        with patch.object(tui, "_ui", None), patch.object(sys, "stdin", io.StringIO()):
            with patch.object(sys, "stderr", io.StringIO()) as out:
                self.assertIsNone(screens.sessions(None))
                with patch.object(creds, "connected", return_value={}):
                    self.assertIsNone(screens.direct(None))
                self.assertIn("No sessions yet.", out.getvalue())
                self.assertIn("No models are available.", out.getvalue())
                self.assertNotIn("Number", out.getvalue())
                sessions.save(sessions.new(Path.cwd(), profile="balanced"))
                for screen in (screens.card, screens.sessions, screens.direct):
                    self.assertIsNone(screen(None))
