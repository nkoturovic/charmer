import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import charmer
from charmer import catalog, creds, lineup, profiles, scope, sessions, util


class LiveProfileTest(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"HOME": home}, clear=True))
        cat = catalog.load()
        connected = {"anthropic": "account", "openai": "account"}
        self.enterContext(patch.object(creds, "connected", return_value=connected))
        rec = sessions.new(home, profile="balanced")
        self.sid = rec["id"]
        sessions.save(rec)
        self.folder = scope.write(rec, profiles.for_record(rec, cat, connected), cat, connected)

    def test_set_accepts_dotted_model_keys(self):
        self.assertIn("next resume", lineup.run("set lead=astra-6.2", self.sid))
        self.assertEqual(sessions.load(self.sid)["lineup"]["lead"], "astra-6.2")

    def test_profile_changes_agents_but_keeps_the_running_lead_and_effort(self):
        result = lineup.run("profile economy", self.sid)
        self.assertIn("/reload-plugins", result)
        lines = (self.folder / "lineup.md").read_text().splitlines()
        self.assertTrue(lines[2].startswith("Profile: economy ·"), lines[2])
        self.assertIn("Opus 5.6 · ultracode ·", lines[lines.index("## Lead") + 1])

    def test_no_session_takes_up_a_profile_while_it_is_renamed_or_removed(self):
        save, lock, rec = sessions.save, util.lock, sessions.load(self.sid)
        profiles.save("mine", {"lead": "sol"})
        follower = sessions.new("/", profile="mine")
        full = OSError(28, "No space left on device")
        for change, args, error in ((profiles.rename, ("mine", "work"), full), (profiles.remove, ("mine",), full),
                                    (profiles.rename, ("mine", "work"), None), (profiles.remove, ("work",), None)):
            save(dict(follower, profile=args[0]))
            answers = []

            def meanwhile(changed):
                save(changed)
                if not answers:  # The first change: both names exist now, and one of them is about to go.
                    answers.extend(lineup.run(f"profile {name}", self.sid) for name in ("mine", "work"))
                    if error:
                        raise error

            with self.subTest(change=change, error=error), patch.object(sessions, "save", meanwhile), \
                    patch.object(util, "lock", lambda path, wait=10.0: lock(path, 0)):
                try:
                    change(*args)
                except OSError as exc:
                    self.assertIs(exc, error)
                for answer in answers:
                    self.assertIn("charmer.json.lock is held by another charmer command", answer)
                self.assertEqual(len(answers), 2)
            self.assertEqual(sessions.load(self.sid), rec)
            for i in (self.sid, follower["id"]):
                profiles.for_record(sessions.load(i), catalog.load(), {"openai", "anthropic"})
            gone = "work" if error else args[0]
            self.assertIn(f"unknown profile: {gone}", lineup.run(f"profile {gone}", self.sid))
            self.assertEqual(sessions.load(self.sid), rec)

    def test_no_subagents_profile_clears_flag_without_live_agent_rewrite(self):
        cat = catalog.load()
        connected = {"anthropic": "account", "openai": "account"}
        rec = sessions.new(self.folder.parent, profile="direct", no_subagents=True)
        sessions.save(rec)
        folder = scope.write(rec, profiles.for_record(rec, cat, connected), cat, connected)
        self.assertIn("Agent", util.read_json(folder / "settings.json")["permissions"]["deny"])
        result = lineup.run("profile economy", rec["id"])
        self.assertIn("Saved: lead, native agents, workflows and window. Applies at the next resume", result)
        self.assertNotIn(", agents.", result)
        self.assertNotIn("/reload-plugins", result)
        self.assertEqual(list((folder / ".claude/agents").glob("cm-*.md")), [])
        saved = sessions.load(rec["id"])
        self.assertEqual((saved["profile"], saved["no_subagents"], saved["generation"]), ("economy", False, 1))
        follow = lineup.run("set explorer=sol:high", rec["id"])
        self.assertIn("Saved: cm-explorer", follow)
        self.assertIn("next resume", follow)
        self.assertNotIn("/reload-plugins", follow)
        self.assertEqual(list((folder / ".claude/agents").glob("cm-*.md")), [])
        self.assertEqual(sessions.load(rec["id"])["lineup"]["agents"]["cm-explorer"], "sol:high")


class LineupTest(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.rec = sessions.new(home, profile="small")
        self.sid = self.rec["id"]
        self.enterContext(patch.dict(os.environ, {"HOME": home, "CHARMER_MANAGED_ID": self.sid}))
        sessions.save(self.rec)
        self.folder = util.state_dir() / "scopes" / self.sid
        self.files = self.folder / ".claude/agents"
        self.settings = self.folder / "settings.json"
        self.scope = self.enterContext(patch.object(charmer, "scope", create=True))
        self.scope.dir_for.return_value = self.folder
        self.scope.rewrite_agents.side_effect = self.rewrite
        profiles = self.enterContext(patch.object(charmer, "profiles", create=True))
        self.docs = {
            "small": {"seed": True, "lead": "one", "agents": {"cm-explorer": "one"}},
            "next": {"lead": "two", "workflows": "off", "agents": {"cm-explorer": "three", "cm-reviewer": "two"}},
        }
        profiles.get.side_effect = self.docs.__getitem__
        profiles.evaluate.side_effect = self.evaluate
        profiles.for_record.side_effect = lambda rec, cat, connected: self.evaluate(
            rec["lineup"] or self.docs[rec["profile"]], cat, connected)
        models = {k: {"provider": k, "efforts": ["low", "high"], "default_effort": "low", "context": 300000}
                  for k in ("one", "two", "three")}
        providers = {k: {"kind": "anthropic"} for k in models}
        cat = SimpleNamespace(models=models, providers=providers, aliases={})
        self.enterContext(patch.object(catalog, "load", return_value=cat))
        self.connected = dict.fromkeys(models, "key")
        self.enterContext(patch.object(creds, "connected", return_value=self.connected))
        util.write_json(self.settings, {"model": catalog.selector(cat, "one"),
                                        "availableModels": catalog.all_selectors(cat, ["one", "two"])})
        self.rewrite(self.folder, self.evaluate(self.docs["small"], cat, self.connected, "small"), cat, 1)
        self.writes = []
        write = util.write_private

        def track(path, data):
            self.writes.append(path.name)
            write(path, data)

        self.enterContext(patch.object(util, "write_private", side_effect=track))

    def evaluate(self, doc, cat, connected, profile=None):
        def binding(ref):
            key, _, effort = ref.partition(":")
            selector = catalog.selector(cat, key, effort or None)
            return SimpleNamespace(key=key, provider=key, effort=effort or "low", selector=selector)

        agents = {}
        for role, ref in doc.get("agents", {}).items():
            if role not in ("cm-explorer", "cm-reviewer"):
                raise util.CharmerError("unknown role", "use /cm show")
            item = binding(ref)
            if item.provider in connected:
                agents[role] = item
        return SimpleNamespace(lead=binding(doc["lead"]), agents=agents, profile=profile,
                               options={"workflows": doc.get("workflows", "native")})

    def rewrite(self, folder, live, cat, generation):
        text = f"# charmer lineup (lineup_generation {generation})\n\nProfile: {live.profile or 'custom'} · window 300000\n"
        text += f"Lead: {live.lead.selector}\n"
        for role, agent in live.agents.items():
            util.write_private(self.files / f"{role}.md", f"---\nmodel: {agent.selector}\neffort: {agent.effort}\n---\n")
            text += f"{role}: {agent.selector}\n"
        for path in self.files.glob("cm-*.md"):
            if path.stem not in live.agents:
                path.unlink()
        util.write_private(folder / "lineup.md", text)
        util.write_private(folder / "lineup.gen", f"{generation} abcdef123456\n")

    def cm(self, request):
        text = lineup.run(request, os.environ["CHARMER_MANAGED_ID"])
        self.assertIsInstance(text, str)
        self.assertTrue(text)
        return text

    def test_request_edits_the_record_without_changing_the_live_session(self):
        doc, role = lineup.request(self.rec, ["set", "explorer=two:high"])
        self.assertEqual(role, "cm-explorer")
        self.assertEqual(doc["agents"][role], "two:high")
        self.assertIsNone(self.rec["profile"])
        self.assertEqual(self.rec["lineup"], doc)
        self.assertEqual(self.writes, [])

    def test_show_and_grammar(self):
        for request in ("", "show"):
            self.assertEqual(self.cm(request), (self.folder / "lineup.md").read_text())
        for bad in ("show all", "set", "set lead", "set explorer=", "set explorer=two:", "set explorer=one:low:high",
                    "set explorer=unknown", "set missing=one", "unset lead", "unset explorer=one", "profile", "!show"):
            self.assertIn("charmer:", self.cm(bad), bad)
        self.assertEqual(self.writes, [])
        self.assertIn("session", lineup.run("show", None))

    def test_live_agent_order_generation_and_reload(self):
        text = self.cm("set explorer=two:high")
        self.assertEqual(self.writes, ["cm-explorer.md", "lineup.md", "lineup.gen", f"{self.sid}.json"])
        self.assertIn("lineup_generation 2", text)
        self.assertIn("cm-explorer: charmer-two-high[1m]", text)
        self.assertIn("Do not continue", text)
        self.assertTrue(text.endswith("Type /reload-plugins to use it; agents already running keep their model."))
        rec = sessions.load(self.sid)
        self.assertEqual(rec["generation"], 2)
        self.assertIsNone(rec["profile"])
        self.assertEqual(rec["lineup"], {"lead": "one", "agents": {"cm-explorer": "two:high"}})
        self.assertEqual(self.docs["small"]["agents"], {"cm-explorer": "one"})
        self.cm("unset cm-explorer")
        self.assertFalse((self.files / "cm-explorer.md").exists())
        self.assertEqual(sessions.load(self.sid)["lineup"]["agents"], {})
        self.assertEqual(sessions.load(self.sid)["generation"], 3)

    def test_outside_available_models_stays_deferred_across_another_change(self):
        text = self.cm("set cm-explorer=three")
        self.assertIn(f"Applies at the next resume: charmer -r {self.sid}", text)
        self.assertNotIn("/reload-plugins", text)
        self.assertEqual(self.writes, [f"{self.sid}.json"])
        self.assertIn("cm-explorer=three", self.cm("show"))
        self.cm("set reviewer=two")
        self.assertIn("charmer-one-low", (self.files / "cm-explorer.md").read_text())
        self.assertEqual(sessions.load(self.sid)["lineup"]["agents"]["cm-explorer"], "three")

    def test_disconnected_agent_changes_only_the_record(self):
        del self.connected["two"]
        self.assertIn("next resume", self.cm("set explorer=two"))
        self.assertEqual(self.writes, [f"{self.sid}.json"])
        self.assertEqual(sessions.load(self.sid)["generation"], 1)

    def test_agent_changes_keep_a_user_model_switch(self):
        sessions.save(dict(self.rec, lead="CHARMER-TWO-HIGH[1M]"))
        text = self.cm("set explorer=two")
        self.assertIn("Lead: charmer-two-high", text)
        self.assertEqual(sessions.load(self.sid)["lead"], "CHARMER-TWO-HIGH[1M]")

    def test_no_subagents_is_not_a_deferred_change(self):
        sessions.save(dict(self.rec, no_subagents=True))
        self.assertIn("--no-subagents", self.cm("set explorer=two"))
        self.scope.rewrite_agents.assert_not_called()
        self.assertEqual(sessions.load(self.sid)["profile"], "small")

    def test_new_lead_never_goes_live(self):
        sessions.save(dict(self.rec, lead="charmer-one-low[1m]"))
        self.writes.clear()
        self.assertIn("next resume", self.cm("set lead=two:high"))
        self.assertEqual(self.writes, [f"{self.sid}.json"])
        rec = sessions.load(self.sid)
        self.assertIsNone(rec["lead"])
        self.assertEqual(rec["lineup"]["lead"], "two:high")
        self.assertIn("lead=two:high", self.cm("show"))
        self.assertIn("Lead: charmer-one-low", self.cm("set explorer=two"))

    def test_profile_splits_agents_from_lead_options_and_deferred_roles(self):
        result = self.cm("profile next")
        self.assertIn("cm-reviewer: charmer-two-low", result)
        self.assertIn("cm-explorer: charmer-one-low", result)
        self.assertIn("Lead: charmer-one-low", result)
        self.assertIn("lead, native agents, workflows and window, cm-explorer", result)
        self.assertIn("next resume", result)
        self.assertIn("/reload-plugins", result)
        self.assertNotIn("settings.json", self.writes)
        self.assertIn("Next resume: profile next", self.cm("show"))
        rec = sessions.load(self.sid)
        self.assertEqual((rec["profile"], rec["lineup"], rec["generation"]), ("next", None, 2))

    def test_failed_write_returns_text_without_advancing_record(self):
        self.scope.rewrite_agents.side_effect = OSError("unavailable")
        self.assertIn("resume", self.cm("set reviewer=two"))
        self.assertEqual(sessions.load(self.sid), self.rec)
