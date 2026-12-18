"""Measure the pinned client through the real gateway. Run with tests/e2e/run.sh."""

import json
import os
import subprocess
import time
from pathlib import Path

from charmer import catalog, profiles, scope, sessions, util
from tests.e2e.fixture import message
from tests.e2e.gateway import GatewayCase, TOKEN
from tests.e2e.term import Terminal, child

LEAD = "charmer-a-high[1m]"
SECOND = "charmer-b[1m]"
# Observe the client settings at hook entry, not after the switch has finished.
OBSERVER = '''#!/usr/bin/env python3
import json, subprocess, sys
from pathlib import Path
settings = Path.home() / ".claude/settings.json"
saved = json.loads(settings.read_text()).get("model") if settings.exists() else None
raw = sys.stdin.read()
obj = json.loads(raw)
result = subprocess.run(sys.argv[1:], input=raw, stdout=subprocess.PIPE, text=True)
row = {k: obj.get(k) for k in ("session_id", "source", "to_model")}
with (Path.home() / "events").open("a") as log:
    print(json.dumps(dict(row, event=sys.argv[3], saved=saved, warned="plain claude" in result.stdout)), file=log)
sys.stdout.write(result.stdout)
sys.exit(result.returncode)
'''


def seed(home, *trusted):
    projects = {str(p): {"hasTrustDialogAccepted": True} for p in trusted}
    (home / ".claude.json").write_text(json.dumps(dict(hasCompletedOnboarding=True, projects=projects)))


def until(predicate, seconds=15):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError(f"condition not met after {seconds}s")


class Client(GatewayCase):
    agents = [role for role in profiles.ROLES if role != "cm-lead"]

    def setUp(self):
        super().setUp()
        self.project = util.private_dir(self.root / "project")
        self.scopes = util.private_dir(util.state_dir() / "scopes")
        self.events = self.root / "events"
        self.client = os.environ["CHARMER_TEST_CLAUDE"]
        self.assertTrue(os.environ["CHARMER_TEST_CLAUDE_VERSION"])
        self.assertEqual(os.environ["DISABLE_AUTOUPDATER"], "1")
        self.assertEqual(os.environ["DISABLE_UPDATES"], "1")
        seed(self.root, self.project, self.scopes)
        connected = {"a": "key", "b": "key"}
        doc = dict(lead="a:high", agents={name: name for name in self.agents})
        record = sessions.new(self.project, lineup=doc)
        record["epoch"] = 1
        self.sid = record["id"]
        lineup = profiles.evaluate(doc, self.cat, connected)
        folder = scope.write(record, lineup, self.cat, connected)
        sessions.save(record)
        self.settings = folder / "settings.json"
        self.argv = [self.client, "--session-id", self.sid, "--settings", self.settings, "--add-dir", folder,
                     "--model", LEAD, "--effort", "high", "--append-system-prompt-file", folder / "lead.md"]
        win = scope.window(lineup, self.cat, catalog.config()["settings"])
        self.env = dict(os.environ, SHELL="/bin/bash", USER="tester", CLAUDE_CODE_TMPDIR=os.environ["TMPDIR"])
        self.env.update(scope.common_env(record, win))

    def observe(self):
        observer = self.root / "observe"
        observer.write_text(OBSERVER)
        observer.chmod(0o700)
        settings = util.read_json(self.settings)
        for rules in settings["hooks"].values():
            hook = rules[0]["hooks"][0]
            hook["command"] = f"{observer} {hook['command']}"
        util.write_json(self.settings, settings)

    def hooks(self):
        return [json.loads(line) for line in self.events.read_text().splitlines()] if self.events.exists() else []

    def turn(self, prompt, *args, status=0):
        with child([*self.argv, "-p", prompt, *args], cwd=self.project, env=self.env, stdin=subprocess.DEVNULL,
                   text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as p:
            out, err = p.communicate(timeout=90)
            self.assertEqual(p.returncode, status, (out[-500:], err[-500:]))
        self.assertTrue(any(r["model"] == "wire-a" for r in self.up.rows), self.up.rows)
        return out.strip()

    def terminal(self):
        return Terminal(self.argv, cwd=self.project, env=self.env)

    def delegate(self, roles, outside=None):
        # Implementers start in separate worktrees, even when they only reply.
        subprocess.run(["git", "init", "-q"], cwd=self.project, check=True)
        subprocess.run(["git", "-c", "user.email=test@example.invalid", "-c", "user.name=Test", "commit",
                        "-qm", "fixture", "--allow-empty"], cwd=self.project, check=True)
        if outside:
            settings = util.read_json(self.settings)
            settings["availableModels"] = [s for s in settings["availableModels"] if catalog.alias(s) != "charmer-" + outside]
            util.write_json(self.settings, settings)
        self.up.roles = roles
        out = self.turn("delegate")
        self.assertTrue(any(r["result"] and r["reply"] in out.splitlines() and r["model"] == "wire-a" for r in self.up.rows), out)
        self.assertEqual(self.up.rows[0]["model"], "wire-a")
        for role in roles:
            rows = [r for r in self.up.rows if r["markers"] == [role] and not r["result"]]
            self.assertEqual({r["model"] for r in rows}, {"wire-a" if role == outside else "wire-" + role}, role)
            for row in rows:
                self.assertFalse(set(row["tools"]).intersection(profiles.ROLES[role]["disallowed_tools"]), role)

    def test_c1_delegation(self):
        self.delegate(self.agents)

    def test_c2_fence(self):
        self.delegate(["cm-analyst", "cm-explorer"], outside="cm-analyst")

    def test_c3_auth(self):
        self.assertEqual(self.call("/v1/models", token=None)[0], 401)
        settings = util.read_json(self.settings)
        # Leave only the settings layer as a source of the helper's URL.
        expected = self.env.pop("ANTHROPIC_BASE_URL")
        log = self.root / "helper.log"
        settings["apiKeyHelper"] = f'''value=$({settings["apiKeyHelper"]}); rc=$?
echo "$ANTHROPIC_BASE_URL $rc ${{#value}}" >> {log}
printf %s "$value"; exit "$rc"'''
        util.write_json(self.settings, settings)
        self.up.script = lambda body, row: row.update(held=True)
        with child([*self.argv, "-p", "auth"], cwd=self.project, env=self.env, stdin=subprocess.DEVNULL,
                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as p:
            until(self.up.started.exists)
            env = Path(f"/proc/{p.pid}/environ").read_bytes()
            self.assertNotIn(TOKEN.encode(), env)
            self.assertNotIn(b"ANTHROPIC_AUTH_TOKEN=", env)
            self.assertNotIn(b"ANTHROPIC_API_KEY=", env)
            self.up.release.touch()
            out, err = p.communicate(timeout=30)
            self.assertEqual(p.returncode, 0, err)
        self.assertTrue(any(r["model"] == "wire-a" and r["reply"] in out for r in self.up.rows))
        self.assertEqual(self.up.last[1].get("x-api-key"), "fixture-a")
        self.assertEqual(set(log.read_text().splitlines()), {f"{expected} 0 {len(TOKEN)}"})
        settings["env"]["ANTHROPIC_BASE_URL"] = self.up.url
        util.write_json(self.settings, settings)
        self.argv[2] = sessions.new(self.project)["id"]
        with child([*self.argv, "-p", "wrong address"], cwd=self.project, env=self.env, stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL):
            until(lambda: self.up.url in log.read_text())
        self.assertEqual(log.read_text().splitlines()[-1], f"{self.up.url} 1 0")

    def test_c4_hooks(self):
        self.observe()
        with self.terminal() as t:
            t.wait("for shortcuts")
            t.send("first turn\r")
            t.wait("fixture reply [0-9]+")
            self.assertTrue(any(r["notice"] and r["model"] == "wire-a" for r in self.up.rows))
            t.send("/clear\r")
            until(lambda: any(e["source"] == "clear" for e in self.hooks()))
            cleared = next(e for e in self.hooks() if e["source"] == "clear")
            self.assertNotEqual(cleared["session_id"], self.sid)
            self.assertEqual(sessions.load(self.sid)["runtime_id"], cleared["session_id"])
            t.send("/model charmer-cm-analyst[1m]\r")
            t.wait("not offered in this session")
            self.assertIsNone(sessions.load(self.sid)["lead"])
            t.send("/model\r")
            t.wait("wire-b")
            self.assertRegex(t.text(), r"Default\s*\(recommended\)")
            t.send("\033[B\r")
            until(lambda: any(e["event"] == "postmodel" for e in self.hooks()))
            event = next(e for e in self.hooks() if e["event"] == "postmodel")
            self.assertEqual(event["source"], "picker")
            self.assertTrue(any(e["event"] == "premodel" and e["to_model"] == SECOND for e in self.hooks()))
            self.assertEqual(sessions.load(self.sid)["lead"], SECOND)
            self.assertEqual(event["saved"], SECOND)
            self.assertTrue(event["warned"])

    def test_c5_window(self):
        self.observe()
        trigger = (500000 - 20000) * 90 // 100
        large = " ".join(f"sample-{i}" for i in range(5000))

        def usage(body, row):
            if "Agent" in row["tools"]:
                row["reply"] = f"DONE-{i}"
                return message(body, [{"type": "text", "text": row["reply"]}], tokens=tokens)

        self.up.script = usage
        with self.terminal() as t:
            t.wait("for shortcuts")
            for i, tokens in enumerate([12, 12, trigger - 3000, trigger + 3000, 12]):
                t.send(f"\033[200~{large}\033[201~\r" if i == 2 else f"turn {i}\r")
                t.wait(f"DONE-{i}")
                sources = [event["source"] for event in self.hooks()]
                self.assertEqual("compact" in sources, i == 4, (i, sources, t.text()[-800:]))

    def test_c6_questions(self):
        seed(self.root, self.project)
        with self.terminal() as t:
            t.wait("Adding a new directory.*Yes, add it")
            self.assertNotRegex(t.text(), r"Remote\s*Control")
            t.send("\x1b", answer=True)
            self.assertEqual(t.process.wait(timeout=10), 1)
        seed(self.root, self.project, self.scopes)
        with self.terminal() as t:
            t.wait("for shortcuts")
            self.assertNotRegex(t.text(), r"Adding\s*a\s*new\s*directory|Remote\s*Control")
            t.send("/cm")
            t.wait("Show or change")
            self.up.roles = ["cm-analyst"]
            t.send("\r")
            t.wait("fixture reply [0-9]+")
            until(lambda: any(r["model"] == "wire-cm-analyst" and "cm-analyst" in r["markers"] for r in self.up.rows))

    def test_c7_defaults(self):
        out = self.turn("defaults", "--verbose", "--output-format", "stream-json")
        events = [json.loads(line) for line in out.splitlines()]
        init = next(e for e in events if e.get("subtype") == "init")
        self.assertEqual(init["permissionMode"], "default")
        self.assertRegex(events[-1]["result"], "fixture reply [0-9]+")
        self.assertFalse(any("manifest" in r["path"].lower() for r in self.up.rows))

    def test_c8_refusal(self):
        self.assertIn("claude-fable-5-1", self.cat.providers["a"]["passthrough"])
        blocks = [{"type": "text", "text": "fixture refused"}]
        self.up.script = lambda body, row: message(body, blocks, "refusal")
        self.assertIn("wire-a · high · a can't help", self.turn("test refusal", status=1))
        self.assertEqual({r["model"] for r in self.up.rows}, {"wire-a"})

    def test_c9_result(self):
        blocks = [{"type": "text", "text": "C9-TEXT"}, {"type": "redacted_thinking", "data": "openrouter.reasoning:abc"}]
        self.up.script = lambda body, row: message(body, blocks)
        self.assertEqual(self.turn("test trailing reasoning"), "C9-TEXT")

    def test_c10_skill(self):
        def echo(body, row):
            text = json.dumps(body.get("messages", []))
            for marker in ("Next resume: lead=a:high", "unknown /cm request"):
                if marker in text:
                    return message(body, [{"type": "text", "text": marker}])

        self.up.script = echo
        self.assertIn("Next resume: lead=a:high", self.turn("/cm"))
        self.argv[2] = sessions.new(self.project)["id"]
        self.assertIn("unknown /cm request", self.turn("/cm invalid"))
