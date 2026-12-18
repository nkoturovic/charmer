import argparse
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from charmer import util
from tools import live, release


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_section_matches_utc_commit_day_and_stops_at_next_heading(self):
        text = f"## [{release.VERSION}] — 2026-12-18\n\n### Notes\nA release.\n"
        self.assertEqual(release.notes("# Changes\n" + text + "\n## Earlier\n", "2026-12-18"), text)
        for wrong in (text + text, "", text.replace("18", "17"), text.replace("—", "-")):
            with self.assertRaises(util.CharmerError):
                release.notes(wrong, "2026-12-18")

    def test_docs_links_and_drafting_markers(self):
        docs = self.root / "docs"
        docs.mkdir()
        root = self.root / "README.md"
        root.touch()
        page = docs / "index.md"
        page.write_text("[start](../README.md) [web](https://example.org) [here](#test)\n# Test\n")
        release.check_docs(self.root)
        root.write_text("<!-- TODO: release -->")
        with self.assertRaises(util.CharmerError):
            release.check_docs(self.root)
        root.unlink()
        with self.assertRaises(util.CharmerError):
            release.check_docs(self.root)
        root.touch()
        page.write_text("[section](#not-found)")
        with self.assertRaises(util.CharmerError):
            release.check_docs(self.root)

    def test_same_size_different_bytes_stop_release(self):
        local = self.root / "SHA256SUMS"
        remote = self.root / "other"
        local.write_bytes(b"abc\n")
        remote.write_bytes(local.read_bytes())
        release.compare(local, remote)
        for wrong in (b"abd\n", b"abc\r\n"):
            remote.write_bytes(wrong)
            with self.assertRaises(util.CharmerError):
                release.compare(local, remote)

    def test_previous_updater_contract(self):
        client = json.loads(release.claude.CONTRACT.read_bytes())["verified"][0]
        hashes = dict.fromkeys(release.BUNDLES, "a" * 64)
        assets = {n: {"target": t, "sha256": hashes[n]} for n, t in release.BUNDLES.items()}
        day = "2026-12-18"
        doc = dict(format=1, name="charmer", version=release.VERSION, release_date=day,
                   state_format=4, test_build=False, claude_code=client, assets=assets)
        release.check_manifest(doc, hashes, day)
        for change in (dict(state_format=5), dict(test_build=True), dict(version="2.6.1"), dict(release_date=""),
                       dict(assets={}), dict(claude_code=dict(client, platforms={}))):
            with self.subTest(change=change), self.assertRaises(util.CharmerError):
                release.check_manifest(doc | change, hashes, day)
        with self.assertRaises(util.CharmerError):
            release.check_manifest(doc, dict.fromkeys(hashes, "b" * 64), day)

    def test_prompt_defaults_to_no_including_eof(self):
        for answer in ("", "\n", "n\n", "publish\n", "yes\n"):
            with patch("sys.stdin", io.StringIO(answer)), contextlib.redirect_stdout(io.StringIO()) as out:
                if answer == "yes\n":
                    release.confirm("Publish?")
                else:
                    with self.assertRaises(util.CharmerError):
                        release.confirm("Publish?")
                self.assertEqual(out.getvalue(), "Publish? [y/N] ")

    def test_replaced_draft_stops_after_confirmation_before_publication(self):
        with (patch.object(release, "verify_tag"), patch.object(release, "release_files", return_value=({}, {})),
              patch.object(release, "head", return_value="1234"), patch.object(release, "run") as run,
              patch.object(release, "compare_assets", side_effect=util.CharmerError("changed")),
              patch("sys.stdin", io.StringIO("y\n")), contextlib.redirect_stdout(io.StringIO()) as out):
            with self.assertRaisesRegex(util.CharmerError, "changed"):
                release.promote(self.root, False)
            self.assertIn(f"Publish {release.TITLE} ({release.TAG}, 1234)", out.getvalue())
            run.assert_not_called()

    def test_live_only_approved_once_in_private_home(self):
        home = self.root
        cmd = home / ".local/bin/charmer"
        cmd.parent.mkdir(parents=True)
        cmd.write_text('''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
if sys.argv[1:] == ["gateway", "stop"]:
    sys.exit()
assert os.environ["DISABLE_AUTOUPDATER"] == os.environ["DISABLE_UPDATES"] == "1"
assert "TEST_API_KEY" not in os.environ and "CLAUDE_CONFIG_DIR" not in os.environ
with (Path.home() / "calls").open("a") as log:
    print(sys.argv[2], file=log)
if sys.argv[2] == "or-gemini":
    name = str(Path.cwd() / "fixture.txt")
    call = dict(type="tool_use", name="Read", input=dict(file_path=name))
    print(json.dumps(dict(type="assistant", message=dict(content=[call]))))
    print(json.dumps(dict(type="result", result=Path(name).read_text())))
elif sys.argv[2] != "deepseek-flash":
    print(sys.argv[sys.argv.index("-p") + 1].split(": ")[-1])
''')
        cmd.chmod(0o700)
        key = home / "test.env"
        key.write_text("TEST_API_KEY=fixture\n")
        args = argparse.Namespace(home=home, key_file=key, approve=[])
        self.assertTrue(all(line.endswith("not approved") for line in live.checks(args)))
        self.assertFalse((home / "calls").exists())
        args.approve = ["or-gpt", "or-gpt", "or-gemini-read", "deepseek-flash"]
        with patch.dict(os.environ, TEST_API_KEY="fixture", CLAUDE_CONFIG_DIR="outside"):
            lines = live.checks(args)
        self.assertEqual((home / "calls").read_text().splitlines(), ["or-gpt", "or-gemini", "deepseek-flash"])
        self.assertIn("or-gpt: ok", lines)
        self.assertIn("or-gemini-read: ok", lines)
        self.assertIn("deepseek-flash: failed: missing nonce", lines)
        settings = json.loads((home / ".config/charmer/charmer.json").read_bytes())["settings"]
        self.assertFalse(settings["auto_refresh"])
        self.assertEqual(settings["key_file"], str(key.resolve()))
