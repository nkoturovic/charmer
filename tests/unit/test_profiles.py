import errno
import itertools
import os
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from charmer import catalog, profiles, sessions, util
from charmer.util import CharmerError


class ProfilesTest(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"HOME": home}, clear=True))
        self.cat = catalog.load()

    def test_store_and_seed_override(self):
        seed = profiles.get("balanced")
        self.assertTrue(seed["seed"])
        self.assertIn("balanced", profiles.names())
        with self.assertRaises(CharmerError):
            profiles.remove("balanced")
        profiles.copy("balanced", "mine")
        self.assertNotIn("seed", profiles.get("mine"))
        with self.assertRaises(CharmerError):
            profiles.copy("openai", "mine")
        profiles.save("balanced", {"lead": "sol"})
        self.assertEqual(profiles.get("balanced"), {"lead": "sol"})
        profiles.set_default("balanced")
        profiles.remove("balanced")
        self.assertEqual(profiles.get("balanced"), seed)
        # The built-in took the name back, so it is still the default.
        self.assertEqual(catalog.config()["settings"]["default_profile"], "balanced")
        profiles.set_default("mine")
        profiles.remove("mine")
        self.assertIsNone(catalog.config()["settings"]["default_profile"])
        with self.assertRaises(CharmerError):
            profiles.get("mine")
        with self.assertRaises(CharmerError):
            profiles.save("bad", {"lead": "sol:never"})
        self.assertNotIn("bad", profiles.names())

    def test_rename_takes_the_default_and_the_sessions_along(self):
        profiles.copy("claude", "mine")
        profiles.set_default("mine")
        follower, other = (sessions.new("/", profile=name) for name in ("mine", "openai"))
        for rec in (follower, other):
            sessions.save(rec)
        before = (catalog.config(), [sessions.load(r["id"]) for r in (follower, other)])
        for src, dst, reason in (("claude", "new", "built-in"), ("mine", "openai", "already exists"), ("mine", " ", "invalid"),
                                 ("gone", "new", "unknown profile")):
            with self.subTest(src=src, dst=dst), self.assertRaisesRegex(CharmerError, reason):
                profiles.rename(src, dst)
        self.assertEqual((catalog.config(), [sessions.load(r["id"]) for r in (follower, other)]), before)
        doc = profiles.get("mine")
        profiles.rename("mine", "work")  # Nothing is connected: the saved default moves, not the one in effect.
        self.assertEqual((profiles.get("work"), catalog.config()["settings"]["default_profile"]), (doc, "work"))
        self.assertNotIn("mine", profiles.names())
        self.assertEqual([sessions.load(r["id"])["profile"] for r in (follower, other)], ["work", "openai"])
        profiles.remove("work")
        rec = sessions.load(follower["id"])
        self.assertEqual((rec["profile"], rec["lineup"]), (None, doc))
        self.assertEqual(profiles.for_record(rec, self.cat, {"anthropic": "account"}).lead.key, "opus")
        # A built-in comes back under its own name, so its sessions go on following it.
        profiles.save("openai", {"lead": "sol"})
        profiles.remove("openai")
        self.assertEqual(sessions.load(other["id"]), other)

    def meanwhile(self, name, act):
        """Another command acts just before this one gets the lock with this name."""
        real, acts = util.lock, [act]

        def lock(path, wait=10.0):
            if Path(path).name == name and acts:
                acts.pop()()
            return real(path, wait)

        return patch.object(util, "lock", lock)

    def test_rename_copy_and_removal_do_not_undo_another_command(self):
        profiles.copy("claude", "mine")
        doc, theirs = profiles.get("mine"), {"lead": "sol"}
        for change in (profiles.rename, profiles.copy):
            with self.meanwhile("charmer.json.lock", lambda: profiles.save("work", theirs)):
                with self.subTest(change=change), self.assertRaisesRegex(CharmerError, "already exists"):
                    change("mine", "work")
            self.assertEqual((profiles.get("mine"), profiles.get("work")), (doc, theirs))
            profiles.remove("work")
        rec = sessions.new("/", profile="mine")
        for change, args, choice in ((profiles.rename, ("mine", "work"), dict(profile="openai")),
                                     (profiles.remove, ("work",), dict(profile=None, lineup=theirs))):
            sessions.save(dict(rec, profile=args[0]))
            with self.meanwhile(rec["id"] + ".lock", lambda: sessions.save(rec | choice)):
                change(*args)
            self.assertEqual(sessions.load(rec["id"]), rec | choice)

    def test_a_copy_needs_its_source_until_it_is_saved(self):
        profiles.copy("claude", "mine")
        for change, args in ((profiles.rename, ("mine", "work")), (profiles.remove, ("work",))):
            with self.meanwhile("charmer.json.lock", lambda: change(*args)):
                with self.subTest(change=change), self.assertRaisesRegex(CharmerError, f"unknown profile: {args[0]}"):
                    profiles.copy(args[0], "copy")
            self.assertNotIn("copy", profiles.names())

    def follow(self, count):
        """'mine' is the default, and this many sessions follow it. Returns what reads all of that back."""
        profiles.copy("claude", "mine")
        profiles.set_default("mine")
        ids = sorted(str(uuid.uuid4()) for _ in range(count))
        for i in ids:
            sessions.save(dict(sessions.new("/", profile="mine"), id=i))
        return lambda: (catalog.config(), [sessions.load(i) for i in ids])

    def test_a_full_disk_at_the_last_write_undoes_a_rename_or_removal(self):
        state = self.follow(3)
        before, write = state(), util.write_json

        def full(path, doc, compact=False):
            if path == catalog.config_path() and "mine" not in doc["profiles"]:
                self.assertNotIn("mine", [rec["profile"] for rec in state()[1]])  # Nothing else was left to do.
                raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC), str(path))
            write(path, doc, compact)

        with patch.object(util, "write_json", full):
            for change, args in ((profiles.rename, ("mine", "work")), (profiles.remove, ("mine",))):
                with self.subTest(change=change), self.assertRaisesRegex(OSError, "No space left"):
                    change(*args)
                self.assertEqual(state(), before)

    def test_a_rename_or_removal_that_fails_anywhere_changes_nothing(self):
        self.enterContext(patch.object(os, "fsync"))  # Every step fails once: that is a lot of writing.
        state = self.follow(2)
        before = state()

        def failing(act, nth, how):
            calls = itertools.count(1)

            def run(*args):
                n = next(calls)
                if n < nth or n > nth and how != "from then on":
                    return act(*args)
                if how == "after it took effect":
                    act(*args)
                raise OSError(errno.EIO, os.strerror(errno.EIO), str(args[0]))

            return run

        faults = [(sessions, "load", "once"), (Path, "iterdir", "once")]
        faults += [(util, "write_json", how) for how in ("once", "after it took effect", "from then on")]
        for (change, *args), (module, name, how) in itertools.product(
                ((profiles.rename, "mine", "work"), (profiles.remove, "mine")), faults):
            for nth in itertools.count(1):
                util.write_json(catalog.config_path(), before[0])
                for rec in before[1]:
                    sessions.save(rec)
                with patch.object(module, name, failing(getattr(module, name), nth, how)):
                    try:
                        change(*args)
                        break  # There was no such step any more.
                    except OSError:
                        pass
                with self.subTest(change=change, fails=name, how=how, nth=nth):
                    for rec in state()[1]:  # Not even a full disk takes a session's lineup.
                        profiles.for_record(rec, catalog.load(), {"anthropic"})
                    if how != "from then on":
                        self.assertEqual(state(), before)
            self.assertGreater(nth, 1)
            self.assertNotIn("mine", profiles.names())

    def test_a_failed_rename_or_removal_leaves_every_session_with_its_lineup(self):
        profiles.copy("claude", "mine")
        profiles.set_default("mine")
        ids = sorted(str(uuid.uuid4()) for _ in range(3))
        for i in ids:
            sessions.save(dict(sessions.new("/", profile="mine"), id=i))
        for text in ("{", "[1]", '{"version": 4}', b"\xff"):  # Nobody can resume these, so they must not stop anything.
            util.write_private(util.state_dir() / f"records/{uuid.uuid4()}.json", text)
        (util.state_dir() / f"records/{uuid.uuid4()}.json").mkdir()

        def state():
            return catalog.config(), [sessions.load(i) for i in ids]

        def save(rec):
            write(rec)
            for i in ids:
                profiles.for_record(sessions.load(i), catalog.load(), {"anthropic"})  # Never without one, even in between.

        before, write, lock = state(), sessions.save, util.lock
        self.enterContext(patch.object(sessions, "save", save))
        with sessions.lock(ids[1]), patch.object(util, "lock", lambda path, wait=10.0: lock(path, 0)):
            with self.assertRaisesRegex(CharmerError, "held by another"):
                profiles.rename("mine", "work")
            self.assertEqual(state(), before)
            with self.assertRaisesRegex(CharmerError, "held by another"):
                profiles.remove("mine")
            self.assertEqual(state(), before)
        profiles.rename("mine", "work")
        self.assertEqual([sessions.load(i)["profile"] for i in ids], ["work"] * 3)
        doc = profiles.get("work")
        profiles.remove("work")
        self.assertEqual([(sessions.load(i)["profile"], sessions.load(i)["lineup"]) for i in ids], [(None, doc)] * 3)

    def test_preferences_aliases_and_defaults(self):
        doc = {"lead": ["opus", "sol:ultracode", "astra"],
               "agents": {"cm-explorer": ["haiku", "muse-contributor"], "cm-analyst": "fable"}}
        lineup = profiles.evaluate(doc, self.cat, {"openai", "meta"}, "mine")
        self.assertEqual((lineup.profile, lineup.lead.key, lineup.lead.effort), ("mine", "sol", "ultracode"))
        self.assertEqual(lineup.lead.selector, "charmer-sol-high[1m]")
        explorer = lineup.agents["cm-explorer"]
        self.assertEqual(explorer.key, "muse-ember")
        self.assertEqual(explorer.effort, self.cat.models[explorer.key]["default_effort"])
        self.assertIn("connected", lineup.unbound["cm-analyst"])
        self.assertEqual(lineup.options, {"explore": "replace", "plan": "native", "general_purpose": "off",
                                          "workflows": "native", "no_subagents": False, "compact_percent": None})
        direct = profiles.evaluate(doc, self.cat, {"openai"})
        self.assertEqual((direct.options["explore"], direct.options["general_purpose"]), ("native", "on"))
        self.assertFalse(direct.agents)

    def test_picking_the_profile_lead_keeps_its_effort_on_resume(self):
        for provider, key in (("anthropic", "opus"), ("openai", "astra")):
            saved = catalog.alias(catalog.selector(self.cat, key)).upper()
            rec = {"profile": "balanced", "lead": saved, "no_subagents": False}
            with self.subTest(key=key):
                lineup = profiles.for_record(rec, self.cat, {provider})
                self.assertEqual((lineup.lead.key, lineup.lead.effort), (key, "ultracode"))

    def test_picking_another_lead_still_works_when_the_original_is_disconnected(self):
        rec = {"profile": "claude", "lead": "charmer-sol-xhigh[1m]", "no_subagents": False}
        lineup = profiles.for_record(rec, self.cat, {"openai"})
        self.assertEqual((lineup.lead.key, lineup.lead.effort), ("sol", "xhigh"))

    def test_rejected_choices(self):
        cases = [({}, "needs a model"), ({"lead": "absent"}, "unknown model"), ({"lead": "haiku"}, "cannot lead"),
                 ({"lead": "sol:no"}, "does not offer"), ({"lead": "opus"}, "not connected"),
                 ({"lead": "sol", "agents": {"cm-reviewer": "sol:ultracode"}}, "only the lead"),
                 ({"lead": "sol", "agents": {"cm-other": "sol"}}, "unknown agent"),
                 ({"lead": "sol", "agents": {"cm-lead": "sol"}}, "unknown agent"),
                 ({"lead": "sol", "plan": "replace"}, "plan"), ({"lead": "sol", "compact_percent": 96}, "percent")]
        for doc, reason in cases:
            with self.subTest(doc=doc), self.assertRaisesRegex(CharmerError, reason):
                profiles.evaluate(doc, self.cat, {"openai"})

    def test_default_order_uses_the_lead_only(self):
        self.assertIsNone(profiles.default_name(self.cat, {}))
        profiles.set_default("max")
        self.assertEqual(profiles.default_name(self.cat, {"anthropic"}), "max")
        profiles.set_default(None)
        for name in ("balanced", "claude", "openai", "openrouter", "economy"):
            self.assertEqual(profiles.default_name(self.cat, self.cat.providers), name)
            del self.cat.profiles[name]
        self.assertIsNone(profiles.default_name(self.cat, self.cat.providers))

    def test_routing(self):
        plain, strong = "cm-reviewer", "cm-reviewer-strong"
        agents = {"cm-implementer-light": "haiku", "cm-implementer": "opus", "cm-implementer-strong": "astra",
                  plain: "sol", strong: "or-gpt"}
        self.cat.models["haiku"]["context"] = 120000
        doc = {"lead": "opus", "agents": agents}
        lineup = profiles.evaluate(doc, self.cat, self.cat.providers)
        self.assertEqual(profiles.routing(lineup, self.cat), [
            ("cm-implementer-light", "its check", strong), ("cm-implementer", plain, strong),
            ("cm-implementer-strong", strong, strong), ("cm-lead", strong, strong)])
        self.assertIn("same-family", " ".join(lineup.notes))
        self.assertIn("200,000", " ".join(lineup.notes))
        agents[strong] = "sonnet"
        lineup = profiles.evaluate(doc, self.cat, self.cat.providers)
        self.assertEqual(profiles.routing(lineup, self.cat)[-1], ("cm-lead", plain, plain))
        self.assertEqual(profiles.routing(lineup, self.cat)[-2], ("cm-implementer-strong", strong, strong))
        self.cat.models["sonnet"]["family"] = "unknown"
        lineup = profiles.evaluate(doc, self.cat, self.cat.providers)
        self.assertEqual(profiles.routing(lineup, self.cat)[-1], ("cm-lead", plain, plain))
        self.assertIn("family unknown", " ".join(lineup.notes))
