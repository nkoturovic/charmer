import json
import os
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import charmer
from charmer import sessions, util
from charmer.util import CharmerError


class SessionsTest(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"HOME": home}))
        self.scope = self.enterContext(patch.object(charmer, "scope", create=True))
        self.scope.dir_for.side_effect = lambda sid: util.state_dir() / "scopes" / sid
        self.scope.picker_models.return_value = {"first", "second"}
        self.pid = self.enterContext(patch.object(util, "session_pid", return_value=None))
        self.rec = sessions.new(Path(home) / "project", profile="small")
        self.rec.update(epoch=3, generation=4, last_used="2000-01-01T00:00:00Z")
        self.sid = self.rec["id"]
        sessions.save(self.rec)
        self.folder = self.scope.dir_for(self.sid)
        util.write_private(self.folder / "lineup.md", "# The current lineup\n")
        self.settings = Path(home) / ".claude/settings.json"

    def test_new_and_lock(self):
        rec = sessions.new(self.rec["cwd"], lineup={"lead": "first"})
        self.assertEqual(uuid.UUID(rec["id"]).version, 4)
        self.assertEqual(rec["runtime_id"], rec["id"])
        self.assertEqual((rec["version"], rec["epoch"], rec["generation"]), (5, 0, 1))
        self.assertEqual(sessions.every(), [self.rec])
        with sessions.lock(self.sid), sessions.lock(rec["id"]):
            with self.assertRaises(CharmerError), util.lock(util.state_dir() / f"records/{self.sid}.lock", 0):
                self.fail("record lock not held")
        with self.assertRaises(CharmerError):
            sessions.save(dict(rec, profile="small"))

    def test_lookup_order_and_ambiguity(self):
        other_id = self.sid[:6] + ("00" if self.sid[6:8] != "00" else "11") + self.sid[8:]
        other = dict(self.rec, id=other_id, title=self.sid, runtime_id=str(uuid.uuid4()))
        sessions.save(other)
        for text in (self.sid, self.sid[:8]):
            self.assertEqual(sessions.find(text), self.rec)
        for text in (other["runtime_id"], other["runtime_id"][:8]):
            self.assertEqual(sessions.find(text), other)
        with self.assertRaises(CharmerError):
            sessions.find(self.sid[:5])
        sessions.rename(other, "my run")
        self.assertEqual(sessions.find("my run")["id"], other_id)
        sessions.rename(self.rec, "my run")
        for text in (self.sid[:6], "my run"):
            with self.assertRaises(CharmerError) as err:
                sessions.find(text)
            self.assertIn(self.sid, err.exception.message)
            self.assertIn(other_id, err.exception.message)

    def test_latest_for_recorded_folder(self):
        new = sessions.new(self.rec["cwd"], profile="other")
        sessions.save(new)
        sessions.save(dict(sessions.new("/elsewhere", profile="third"), last_used="2099-01-01T00:00:00Z"))
        self.assertEqual(sessions.latest_for(Path(self.rec["cwd"])), new)
        self.assertIsNone(sessions.latest_for("/unknown"))
        self.assertEqual([r["profile"] for r in sessions.every()], ["third", "other", "small"])

    def test_fork_preserves_recorded_cwd_and_leaves_parent_alone(self):
        parent = dict(self.rec, profile=None, lineup={"lead": "first"}, title="main", no_subagents=True)
        sessions.save(parent)
        fork = sessions.fork_of(parent)
        self.assertEqual(fork["cwd"], self.rec["cwd"])
        self.assertEqual((fork["title"], fork["forked_from"]), ("main (fork)", self.sid))
        self.assertEqual(fork["runtime_id"], fork["id"])
        self.assertNotEqual(fork["id"], self.sid)
        self.assertTrue(fork["no_subagents"])
        self.assertEqual(fork["lineup"], parent["lineup"])
        fork["lineup"]["lead"] = "second"
        self.assertEqual(sessions.every(), [parent])
        self.assertEqual(sessions.fork_of(self.rec)["title"], "small (fork)")
        direct = sessions.new(parent["cwd"], lineup={"lead": "first:high"})
        self.assertEqual(sessions.fork_of(direct)["title"], "direct:first (fork)")

    def test_forget_checks_process_then_removes_only_its_files(self):
        self.pid.return_value = 123
        with self.assertRaisesRegex(CharmerError, "running"):
            sessions.forget(self.rec)
        self.pid.assert_called_once_with(self.folder)
        self.assertTrue(self.folder.exists())
        self.assertEqual(sessions.load(self.sid), self.rec)
        util.write_private(self.settings, "unchanged")
        (self.folder / "link").symlink_to(self.settings.parent)
        self.pid.return_value = None
        sessions.forget(self.rec)
        self.assertFalse(self.folder.exists())
        self.assertFalse(list((util.state_dir() / "records").iterdir()))
        with self.assertRaises(CharmerError):
            sessions.forget({"id": "../../../../.claude"})
        self.assertEqual(self.settings.read_text(), "unchanged")

    def test_forget_ended_older_than(self):
        recent = sessions.new("/project", profile="small")
        sessions.save(recent)
        running = dict(sessions.new("/project", profile="small"), last_used=self.rec["last_used"])
        sessions.save(running)
        self.pid.side_effect = lambda folder: 123 if folder.name == running["id"] else None
        self.assertEqual(sessions.ended(), [recent, self.rec])
        for rec in sessions.ended(30):
            sessions.forget(rec)
        self.assertEqual(sessions.every(), [recent, running])

    def test_a_session_without_a_time_is_listed_last_and_not_taken_for_an_old_one(self):
        recs = [dict(sessions.new("/project", profile="small"), last_used=stamp) for stamp in ("", None, "missing")]
        del recs[2]["last_used"]
        for rec in recs:
            sessions.save(rec)
        self.assertEqual(sessions.every()[0], self.rec)
        self.assertEqual(len(sessions.every()), 4)
        self.assertEqual(sessions.latest_for("/project")["cwd"], "/project")
        self.assertEqual(sessions.ended(30), [self.rec])
        self.assertEqual(len(sessions.ended()), 4)

    def hook(self, event, epoch=3, **payload):
        text = sessions.hook(event, self.sid, epoch, json.dumps(payload))
        self.assertIsInstance(text, str)
        return json.loads(text) if text else None

    def test_start_follows_runtime_id_without_moving_the_project(self):
        for source in ("startup", "resume", "clear", "compact"):
            runtime = self.sid if source == "startup" else str(uuid.uuid4())
            result = self.hook("start", source=source, session_id=runtime, cwd="/somewhere/else")
            out = result["hookSpecificOutput"]
            self.assertEqual(out["hookEventName"], "SessionStart")
            self.assertIn("[charmer lineup notice · lineup_generation 4]", out["additionalContext"])
            self.assertIn(source, out["additionalContext"])
            self.assertTrue(out["additionalContext"].endswith("# The current lineup\n"))
            rec = sessions.load(self.sid)
            self.assertEqual((rec["runtime_id"], rec["cwd"]), (runtime, self.rec["cwd"]))
            self.assertGreater(rec["last_used"], self.rec["last_used"])
        sessions.rename(self.rec, "new title")
        self.assertEqual(sessions.find("new title")["runtime_id"], runtime)

    def test_start_ignores_old_launch_agent_context_and_fork(self):
        for params in ({"source": "clear", "epoch": 2}, {"source": "startup", "agent_id": "abc"}, {"source": "fork"}):
            self.hook("start", session_id=str(uuid.uuid4()), **params)
            self.assertEqual(sessions.load(self.sid), self.rec)
        runtime = str(uuid.uuid4())
        self.hook("start", epoch=4, source="resume", session_id=runtime)
        self.assertEqual(sessions.load(self.sid)["runtime_id"], runtime)

    def test_premodel_exact_normalised_picker_only(self):
        with patch("charmer.catalog.load") as load:
            for model in ("FIRST[1M]", "second", "first[1m][1m]", "fir", "third"):
                out = self.hook("premodel", to_model=model)["hookSpecificOutput"]
                self.assertEqual(out["hookEventName"], "PreModelSwitch")
                allowed = model in ("FIRST[1M]", "second")
                self.assertEqual(out["permissionDecision"], "allow" if allowed else "deny")
                if not allowed:
                    self.assertIn(f"charmer -r {self.sid}", out["permissionDecisionReason"])
            self.scope.picker_models.assert_called_with(self.folder)
            load.assert_not_called()

    def test_hook_leaves_failures_to_the_cli(self):
        for event in ("start", "premodel", "postmodel"):
            with self.subTest(event=event), self.assertRaises(json.JSONDecodeError):
                sessions.hook(event, self.sid, 3, "{")
        self.scope.picker_models.return_value = set()
        with self.assertRaisesRegex(ValueError, "missing model or picker"):
            self.hook("premodel", to_model="first")
        self.scope.picker_models.side_effect = RuntimeError("broken file")
        for event in ("premodel", "postmodel"):
            with self.subTest(event=event), self.assertRaisesRegex(RuntimeError, "broken file"):
                self.hook(event, to_model="first", source="sdk")

    def test_postmodel_only_user_switch_at_current_epoch(self):
        for source, target, epoch in (("auto", "first", 3), ("command", "other", 3),
                                      ("picker", "first", 2), ("sdk", "first", 4)):
            self.assertIsNone(self.hook("postmodel", source=source, to_model=target, epoch=epoch))
            self.assertEqual(sessions.load(self.sid), self.rec)
        for source, target in (("command", "first"), ("picker", "second[1m]"), ("sdk", "first")):
            self.assertIsNone(self.hook("postmodel", source=source, to_model=target))
            self.assertEqual(sessions.load(self.sid)["lead"], target)

    def test_postmodel_warns_only_on_exact_global_save_and_gives_revert(self):
        for saved in ("second", "first[1m]", "FIRST"):
            util.write_json(self.settings, {"model": saved})
            self.assertIsNone(self.hook("postmodel", source="command", to_model="first"))
        util.write_json(self.settings, {"model": "first"})
        result = self.hook("postmodel", source="picker", to_model="first", from_model="second")
        self.assertIn("press s", result["systemMessage"])
        self.assertIn("/model second", result["systemMessage"])
        for previous in (None, "charmer-sol-high[1m]", "CHARMER-ASTRA-MAX"):
            result = self.hook("postmodel", source="picker", to_model="first", from_model=previous)
            self.assertIn('remove "model": "first" from ~/.claude/settings.json', result["systemMessage"])
            self.assertNotIn("/model charmer-", result["systemMessage"].lower())
        self.assertEqual(util.read_json(self.settings), {"model": "first"})
