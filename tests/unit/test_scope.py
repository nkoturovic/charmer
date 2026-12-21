import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from charmer import catalog, profiles, scope, util
from charmer.util import CharmerError


class ScopeTest(unittest.TestCase):
    def setUp(self):
        home = str(Path(self.enterContext(tempfile.TemporaryDirectory())).resolve())
        self.enterContext(patch.dict(os.environ, {"HOME": home, "CHARMER_LAUNCHER": "/opt/my tools/charmer"}, clear=True))
        self.cat = catalog.load()
        self.connected = self.cat.providers
        self.record = {"id": "11111111-1111-4111-8111-111111111111", "epoch": 2, "generation": 4,
                       "cwd": str(Path(home) / "project")}
        self.folder = scope.dir_for(self.record["id"])
        self.path = self.folder / "settings.json"

    def write(self, lead="opus", **options):
        self.lineup = profiles.evaluate({"lead": lead, **options}, self.cat, self.connected, "fixed")
        self.assertEqual(scope.write(self.record, self.lineup, self.cat, self.connected), self.folder)
        return util.read_json(self.path)

    def test_golden_and_hook_policy(self):
        self.cat.models = {key: self.cat.models[key] for key in ("opus", "haiku", "sol")}
        with patch("os.uname") as uname:
            uname.return_value.release = "linux"
            doc = self.write(agents={"cm-explorer": "haiku", "cm-reviewer": "sol:max"})
        self.assertEqual(self.path.read_bytes(), (Path(__file__).parent / "golden/settings.json").read_bytes())
        self.assertEqual(doc["apiKeyHelper"], "'/opt/my tools/charmer' token")
        for event in ("SessionStart", "PreModelSwitch", "PostModelSwitch"):
            hook = doc["hooks"][event][0]["hooks"][0]
            if event == "PreModelSwitch":
                self.assertEqual((hook["timeout"], hook["onFailure"]), (15, "block"))
            else:
                self.assertEqual(hook["timeout"], 5)
                self.assertNotIn("onFailure", hook)
        self.assertEqual(scope.picker_models(self.folder), {"claude-opus-5-6", "charmer-sol-high"})
        util.write_json(self.path, {"modelPicker": {"options": [{"model": "Aa[1M][1m]"}]}})
        self.assertEqual(scope.picker_models(self.folder), {"aa[1m]"})

    def test_windows(self):
        self.cat.models["sol"]["context"] = 272000
        for key, percent, tokens, trigger in [("opus", None, 800000, 702000), ("or-grok", 60, 500000, 288000),
                                              ("sol", 95, 272000, 239000), ("sol", 90, 272000, 226800)]:
            lineup = profiles.evaluate({"lead": key, "compact_percent": percent}, self.cat, self.connected)
            self.assertEqual(scope.window(lineup, self.cat, catalog.SETTINGS_DEFAULTS),
                             scope.Window(tokens, trigger, percent or 90))
        settings = dict(catalog.SETTINGS_DEFAULTS, window_ceiling=200000)
        self.assertEqual(scope.window(lineup, self.cat, settings).tokens, 200000)

    def test_picker_fence_and_capabilities(self):
        self.connected = {"anthropic", "openai", "openrouter"}
        doc = self.write("sol:max", agents={"cm-analyst": "or-grok:high"})
        rows = doc["modelPicker"]["options"]
        picker = {row["model"] for row in rows}
        self.assertTrue(set(catalog.all_selectors(self.cat, ["sol"])) <= picker)
        self.assertIn("charmer-astra-high[1m]", picker)
        self.assertNotIn("charmer-astra-max[1m]", picker)
        self.assertFalse(any("grok" in name or "haiku" in name for name in picker))
        fence = set(doc["availableModels"])
        self.assertTrue(picker <= fence)
        self.assertTrue({"charmer-or-grok-high", "charmer-or-grok-high[1m]"} <= fence)
        self.assertFalse(set(self.cat.providers["anthropic"]["passthrough"]) & fence)
        self.assertNotIn("charmer-muse-high[1m]", fence)
        env = doc["env"]
        self.assertEqual(env["ANTHROPIC_DEFAULT_HAIKU_MODEL"], doc["model"])
        self.assertIn("charmer-or-grok-high=-refusal_fallback", env["CLAUDE_CODE_MODEL_CAPABILITIES"])
        self.assertNotIn("claude-opus", env["CLAUDE_CODE_MODEL_CAPABILITIES"])
        agent = (self.folder / ".claude/agents/cm-analyst.md").read_text()
        self.assertIn("model: charmer-or-grok-high\n", agent)
        self.assertIn("`charmer-or-grok-high`", (self.folder / "lineup.md").read_text())

    def test_role_front_matter(self):
        agents = {role: "sol:high" for role in profiles.ROLES if role != "cm-lead"}
        self.write(agents=agents)
        for role in agents:
            path = self.folder / f".claude/agents/{role}.md"
            header, body = path.read_text().split("\n---\n\n", 1)
            fields = dict(line.split(": ", 1) for line in header.splitlines()[1:])
            self.assertIn("never substitute a generic agent", json.loads(fields["description"]))
            self.assertEqual((fields["name"], fields["model"], fields["effort"]), (role, "charmer-sol-high[1m]", "high"))
            self.assertEqual(fields.get("isolation"), "worktree" if "implementer" in role else None)
            tools = "Edit, Write, NotebookEdit, Agent, Skill" if "reviewer" in role or role == "cm-explorer" else None
            self.assertEqual(fields.get("disallowedTools"), tools)
            self.assertEqual(body, (scope.DATA / profiles.ROLES[role]["prompt_file"]).read_text())

    def test_lineup_skill_and_live_rewrite(self):
        with patch.object(util, "write_private", wraps=util.write_private) as write:
            self.write(agents={"cm-explorer": "sol"})
            self.assertEqual(write.call_args.args[0], self.path)
        skill = (self.folder / ".claude/skills/cm/SKILL.md").read_text()
        self.assertIn("disable-model-invocation: true", skill)
        self.assertIn("allowed-tools: Bash('/opt/my tools/charmer' lineup:*)", skill)
        self.assertTrue(skill.endswith("!`'/opt/my tools/charmer' lineup '$ARGUMENTS'`\n"))
        lead = (self.folder / "lead.md").read_text().split("## Session lineup\n")[1]
        self.assertIn(f"charmer -r {self.record['id']}", lead)
        self.assertIn("run `charmer doctor`", lead)
        self.assertNotIn("fixed", lead)
        self.assertIn("702000", lead)
        self.assertIn("For `/model`, press `s`", lead)
        data = (self.folder / "lineup.md").read_bytes()
        self.assertEqual(data.decode().splitlines()[2], "Profile: fixed · window 800000 · providers: anthropic, openai")
        self.assertIn(b"`/model`: press `s`", data)
        self.assertIn(b"/reload-plugins", data)
        self.assertEqual((self.folder / "lineup.gen").read_text(), f"4 {hashlib.sha256(data).hexdigest()[:12]}\n")
        updated = profiles.evaluate({"lead": "opus", "agents": {"cm-analyst": "or-grok"}}, self.cat, self.connected)
        with catalog.edit_config() as config:
            config["settings"]["window_ceiling"] = 200000
        with patch.object(util, "write_private", wraps=util.write_private) as write:
            scope.rewrite_agents(self.folder, updated, self.cat, 5)
            self.assertEqual([call.args[0].name for call in write.call_args_list], ["cm-analyst.md", "lineup.md", "lineup.gen"])
        self.assertFalse((self.folder / ".claude/agents/cm-explorer.md").exists())
        data = (self.folder / "lineup.md").read_text()
        self.assertTrue(data.startswith("# charmer lineup (lineup_generation 5)\n"))
        self.assertIn("window 800000", data)
        self.assertIn("`charmer-or-grok-high`", data)
        updated.lead.name = "界" * 6000
        with self.assertRaisesRegex(CharmerError, "16,384"):
            scope.rewrite_agents(self.folder, updated, self.cat, 6)

    def test_linked_home_denies_both_spellings_of_protected_paths(self):
        real = util.home() / "var/home"
        real.mkdir(parents=True)
        link = util.home() / "home"
        link.symlink_to(real, target_is_directory=True)
        os.environ["HOME"] = str(link)
        self.folder = scope.dir_for(self.record["id"])
        self.path = self.folder / "settings.json"
        with catalog.edit_config() as config:
            config["settings"]["key_file"] = "~/keys/custom.env"
        deny = self.write()["permissions"]["deny"]
        for prefix in ("~", f"/{link}", f"/{real}"):
            for path in (".config/charmer/**", ".local/share/charmer/**", ".config/anthropic/**",
                         ".claude/.credentials.json", "keys/custom.env"):
                self.assertIn(f"Read({prefix}/{path})", deny)
            for path in (".claude/dev-mods/**", ".local/state/charmer/**", ".config/charmer/**"):
                self.assertIn(f"Edit({prefix}/{path})", deny)

    def test_permission_modes_and_deny_order(self):
        with catalog.edit_config() as config:
            config["settings"]["key_file"] = "~/keys/custom.env"
        os.environ["WSL_DISTRO_NAME"] = "test"
        doc = self.write(plan="off", workflows="off")
        self.assertTrue(doc["disableWorkflows"])
        deny = doc["permissions"]["deny"]
        self.assertEqual(deny[:4], ["Agent(Plan)", "Agent(fork)", "Agent(claude)", "Skill(batch)"])
        self.assertEqual(deny[-5:], ["Read(~/keys/custom.env)", "Read(//mnt/c/Users/*/.claude/**)",
                                    "Edit(//mnt/c/Users/*/.claude/**)", "Read(//mnt/c/Users/*/AppData/Roaming/Anthropic/**)",
                                    "Edit(//mnt/c/Users/*/AppData/Roaming/Anthropic/**)"])
        self.assertEqual(doc["permissions"]["defaultMode"], "default")
        cwd = Path(self.record["cwd"])
        for layer in (cwd / ".claude/settings.local.json", cwd / ".claude/settings.json", util.home() / ".claude/settings.json"):
            util.write_json(layer, {"permissions": {"defaultMode": "plan"}})
            self.assertNotIn("defaultMode", self.write()["permissions"])
            util.write_json(layer, {})
        doc = self.write(no_subagents=True)
        self.assertTrue(doc["disableWorkflows"])
        self.assertEqual(doc["permissions"]["deny"][:2], ["Agent", "Skill(batch)"])
        self.assertEqual(self.write(explore="off", plan="off")["permissions"]["deny"][0], "Agent(fork)")
