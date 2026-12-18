import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from charmer import util


class PrivateFiles(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = root / "new" / "private" / "record"

    def test_private_write_replaces_instead_of_overwriting(self):
        util.write_private(self.path, "first")
        with self.path.open() as reader:
            util.write_private(self.path, b"second")
            self.assertEqual(reader.read(), "first")
        self.assertEqual(self.path.read_bytes(), b"second")
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.path.parent.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.path.parent.parent.stat().st_mode), 0o700)

    def test_private_write_keeps_existing_folder_mode(self):
        self.path.parent.mkdir(parents=True)
        self.path.parent.chmod(0o750)
        util.write_private(self.path, "value")
        self.assertEqual(stat.S_IMODE(self.path.parent.stat().st_mode), 0o750)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

    def test_failed_replace_leaves_only_original(self):
        util.write_private(self.path, "first")
        with patch.object(os, "replace", side_effect=OSError), self.assertRaises(OSError):
            util.write_private(self.path, "second")
        self.assertEqual(self.path.read_text(), "first")
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_lock_timeout_and_release(self):
        with util.lock(self.path):
            with self.assertRaisesRegex(util.CharmerError, "record is held"):
                with util.lock(self.path, wait=0):
                    self.fail("acquired an already held lock")
        with util.lock(self.path, wait=0):
            self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

    def test_json_round_trip(self):
        self.assertEqual(util.read_json(self.path, []), [])
        record = {"title": "café", "values": [True, None, 123]}
        util.write_json(self.path, record)
        self.assertEqual(util.read_json(self.path), record)

    def test_invalid_json_names_file_and_fix(self):
        util.write_private(self.path, "{")
        with self.assertRaises(util.CharmerError) as error:
            util.read_json(self.path, {})
        self.assertIn(f"{self.path} is not valid JSON", error.exception.message)
        self.assertEqual(error.exception.fix, f"fix or remove {self.path}")


class Processes(unittest.TestCase):
    @patch.object(sys, "platform", "linux")
    def test_linux_proc(self):
        proc = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in ("101", "self", "102"):
            (proc / name).mkdir()
        for name in ("101", "self"):
            (proc / name / "cmdline").write_bytes(b"cmd\0--add-dir\0/a b\0")
        with os.scandir(proc) as entries, patch.object(os, "scandir", return_value=entries):
            self.assertEqual(util.processes(), [(101, os.getuid(), ["cmd", "--add-dir", "/a b"])])

    def test_macos_ps(self):
        with patch.object(sys, "platform", "darwin"), patch.object(util.subprocess, "run") as ps:
            ps.return_value.stdout = "  101   502 cmd --add-dir /a b\n  110  501 other\n"
            self.assertEqual(util.processes(), [(101, 502, ["cmd --add-dir /a b"]), (110, 501, ["other"])])

    def test_exact_argument_pair(self):
        scope = Path("/scopes/a b.1")
        for argv in (["cmd", "--add-dir", str(scope)], [f"cmd --add-dir {scope}"],
                     [f"cmd --add-dir {scope} --more"]):
            self.assertTrue(util.has_args(argv, "--add-dir", scope), argv)
        for argv in (["cmd", "--add-dir"], ["cmd", "--add-dir", "other", str(scope)],
                     ["cmd", "--add-dir", str(scope) + "2"], [f"cmd --add-dir {scope}2"],
                     ["cmd --add-dir /scopes/a bx1"]):
            self.assertFalse(util.has_args(argv, "--add-dir", scope), argv)

    def test_session_pid_requires_own_user_and_exact_scope(self):
        uid = os.getuid()
        scope = "/scopes/abc"
        rows = [(11, uid + 1, ["cmd", "--add-dir", scope]), (12, uid, ["cmd --add-dir /scopes/abcd"])]
        with patch.object(util, "processes", return_value=rows):
            self.assertIsNone(util.session_pid(scope))
            for argv in (["cmd", "--add-dir", scope], ["cmd --add-dir /scopes/abc --more"]):
                rows.append((13, uid, argv))
                self.assertEqual(util.session_pid(scope), 13)
                rows.pop()


class Text(unittest.TestCase):
    def test_clean_removes_control_escape_and_bidi_characters(self):
        unsafe = "\x00\a\x1b\x7f\x9b\u200e\u200f\u202a\u202e\u2066\u2069"
        self.assertEqual(util.clean(f"a{unsafe}b\tc\nd\re"), "ab c d e")
        self.assertEqual(util.clean("a\nb", newlines=True), "a\nb")

    def test_cells(self):
        self.assertEqual(util.cells("界"), 2)
        self.assertEqual(util.cells("e\u0301"), 1)

    def test_now(self):
        self.assertRegex(util.now(), r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
