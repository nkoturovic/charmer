import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import ANY, call, patch

import charmer
from charmer import catalog, gateway, launch, profiles, scope, util
from charmer.launch import Target, prepare
from charmer.util import CharmerError


class LaunchTest(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"HOME": home}, clear=True))
        self.addCleanup(os.chdir, Path.cwd())
        self.cwd = Path(home) / "the project"
        self.cwd.mkdir()
        self.new = Target(profile="balanced", cwd=self.cwd)
        self.parent = dict(self.record(self.cwd, "balanced"), id="parent", runtime_id="runtime", epoch=2)
        self.sessions = self.enterContext(patch.object(charmer, "sessions", create=True))
        self.sessions.new.side_effect = self.record
        self.sessions.fork_of.side_effect = lambda p: dict(p, id="child", runtime_id="child", epoch=0, forked_from=p["id"])
        self.sessions.running.return_value = False
        self.sessions.lock.side_effect = lambda sid: util.lock(util.state_dir() / f"records/{sid}.lock", wait=0)
        self.sessions.save.side_effect = lambda r: util.write_json(util.state_dir() / f"records/{r['id']}.json", r)
        self.claude = self.enterContext(patch.object(charmer, "claude", create=True))
        self.claude.path.return_value = Path("/owned/client")
        self.connected = self.enterContext(patch("charmer.creds.connected", return_value={"openai": "account"}))
        self.gateway = self.enterContext(patch.object(launch, "gateway"))
        self.run = self.enterContext(patch("subprocess.run"))
        self.exec = self.enterContext(patch("os.execve"))

    @staticmethod
    def record(cwd, profile=None, lineup=None, no_subagents=False):
        return dict(id="new", runtime_id="new", epoch=0, generation=1, cwd=str(cwd), profile=profile,
                    lineup=lineup, lead=None, no_subagents=no_subagents, forked_from=None)

    def test_plan_and_preview_do_not_write(self):
        args = ["--permission-mode", "plan", "-p", "a message"]
        plan = prepare(self.new, args)
        folder = scope.dir_for("new")
        self.assertEqual(plan.argv, ["/owned/client", "--session-id", "new", "--name", "cm:balanced@the project",
                                     "--settings", str(folder / "settings.json"), "--model", "charmer-astra-high[1m]",
                                     "--effort", "ultracode", "--add-dir", str(folder), "--append-system-prompt-file",
                                     str(folder / "lead.md"), *args])
        plan.env["PRIVATE"] = "private-value"
        text = launch.describe(plan)
        self.assertIn("charmer-astra-high[1m]", text)
        self.assertNotIn("private-value", text)
        self.assertEqual(list(util.home().iterdir()), [self.cwd])
        self.claude.verify.assert_not_called()
        self.assertEqual(self.gateway.mock_calls, [])
        with self.assertRaises(CharmerError):
            prepare(Target(), [])

    def test_resume_and_fork_identity(self):
        self.parent["lead"] = "CHARMER-SOL-XHIGH"
        resume = prepare(Target("resume", session=self.parent), [])
        self.assertEqual(resume.argv[1:4], ["--resume", "runtime", "--name"])
        self.assertNotIn("--system-prompt-snapshot", resume.argv)
        self.assertEqual(resume.lineup.lead.selector, "charmer-sol-xhigh[1m]")
        fork = prepare(Target("fork", session=self.parent, profile="openai"), [])
        self.assertEqual(fork.argv[1:6], ["--resume", "runtime", "--fork-session", "--session-id", "child"])
        self.assertEqual(fork.argv[-2:], ["--system-prompt-snapshot", "off"])
        self.assertEqual(fork.record["profile"], "openai")
        self.assertIsNone(fork.record["lead"])
        later = prepare(Target("resume", session=fork.record), [])
        self.assertEqual(later.argv[1:4], ["--resume", "child", "--name"])
        self.assertEqual(later.argv[-2:], ["--system-prompt-snapshot", "off"])
        self.assertEqual((self.parent["epoch"], self.parent["profile"]), (2, "balanced"))
        for var in ("CLAUDECODE", "CHARMER_MANAGED_ID"):
            with patch.dict(os.environ, {var: "1"}), self.assertRaisesRegex(CharmerError, "cannot fork"):
                prepare(Target("fork", session=self.parent), [])

    def test_resume_unknown_lead_and_missing_profile(self):
        self.parent["lead"] = "retired"
        plan = prepare(Target("resume", session=self.parent), [])
        self.assertEqual(plan.lineup.lead.key, "astra")
        self.assertIn("unavailable", launch.describe(plan))
        self.parent["profile"] = "removed"
        with self.assertRaises(CharmerError) as caught:
            prepare(Target("resume", session=self.parent), [])
        self.assertEqual(caught.exception.fix, "choose a name from charmer profile list")

    def test_resume_keeps_the_connection_fix(self):
        for lead, fix in (("opus", "charmer providers sign-in claude"),
                          ("or-gpt", "charmer providers set-key openrouter")):
            with self.subTest(lead=lead):
                rec = dict(self.parent, profile=None, lineup={"lead": lead})
                with self.assertRaisesRegex(CharmerError, "not connected") as caught:
                    prepare(Target("resume", session=rec), [])
                self.assertEqual(caught.exception.fix, fix)

    def test_resume_offers_a_different_profile_for_invalid_models_or_efforts(self):
        for doc in ({"lead": "retired"}, {"lead": "haiku"}, {"lead": "sol:never"},
                    {"lead": "sol", "agents": {"cm-reviewer": "sol:ultracode"}}):
            rec = dict(self.parent, profile=None, lineup=doc)
            for action, flag in (("resume", ""), ("fork", " --fork")):
                with self.subTest(doc=doc, action=action):
                    with self.assertRaises(CharmerError) as caught:
                        prepare(Target(action, session=rec), [])
                    self.assertEqual(caught.exception.fix, f"charmer -r parent{flag} --profile NAME")

    def test_direct_and_native_policy(self):
        doc = {"lead": "sol:ultracode"}
        plan = prepare(Target(lineup=doc, no_subagents=True, cwd=self.cwd), [])
        self.assertIn("cm:direct:sol@the project", plan.argv)
        self.assertEqual(plan.argv[plan.argv.index("--effort") + 1], "xhigh")
        self.assertEqual(plan.env["CLAUDE_CODE_DISABLE_EXPLORE_PLAN_AGENTS"], "1")
        self.assertTrue(plan.record["no_subagents"])
        plan = prepare(Target(lineup=dict(doc, explore="off", plan="off", workflows="off")), [])
        self.assertIn("xhigh", plan.argv)
        self.assertEqual(plan.env["CLAUDE_CODE_DISABLE_EXPLORE_PLAN_AGENTS"], "1")
        self.assertNotIn("CLAUDE_CODE_DISABLE_EXPLORE_PLAN_AGENTS", prepare(Target(lineup=doc), []).env)

    def test_model_without_an_effort_setting(self):
        with catalog.edit_config() as config:
            config["models"]["simple"] = {"name": "Simple", "provider": "openai", "wire": "simple",
                                          "lead": True, "context": 200000}
        plan = prepare(Target(lineup={"lead": "simple", "agents": {"cm-analyst": "simple"}}, cwd=self.cwd), [])
        self.assertNotIn("--effort", plan.argv)
        launch.perform(plan)
        header = (scope.dir_for("new") / ".claude/agents/cm-analyst.md").read_text().split("\n---\n")[0]
        self.assertNotIn("effort:", header)

    def test_blocked_flags(self):
        flags = ("--model --effort --agent --agents --session-id --resume --fork-session --session-began-as-copy "
                 "--name --settings --disallowedTools --disallowed-tools --plugin-dir --plugin-url --fallback-model "
                 "--continue --disable-slash-commands --autocompact --system-prompt-snapshot --system-prompt "
                 "--append-system-prompt --append-system-prompt-file --model=sol -c -r -rid -n -name")
        for flag in flags.split():
            with self.subTest(flag=flag), self.assertRaises(CharmerError):
                prepare(self.new, [flag])

    def test_updaters_disabled(self):
        os.environ.update(DISABLE_AUTOUPDATER="0", DISABLE_UPDATES="0")
        env = prepare(self.new, []).env
        self.assertEqual((env["DISABLE_AUTOUPDATER"], env["DISABLE_UPDATES"]), ("1", "1"))

    def test_helper_only_environment(self):
        with catalog.edit_config() as config:
            config["providers"]["mistral"] = {"key_name": "SITE_TOKEN"}
            config["settings"]["env_keep"] = ["SAFE_API_KEY", "ANTHROPIC_API_KEY", "SITE_TOKEN",
                                               "PLATFORM_OPENAI_API_KEY", "MISTRAL_API_KEY"]
        inherited = ("ANTHROPIC_AUTH_TOKEN ANTHROPIC_API_KEY CLAUDE_CODE_OAUTH_TOKEN CLAUDE_CODE_USE_GATEWAY "
                     "CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR CLAUDE_CODE_API_KEY_FILE_DESCRIPTOR MISTRAL_API_KEY "
                     "CLAUDE_CONFIG_DIR ANTHROPIC_DEFAULT_OPUS_MODEL CLAUDE_CODE_SUBAGENT_MODEL CLAUDE_CODE_AUTO_MODE_MODEL "
                     "CLAUDE_CODE_WORKFLOW_SUBAGENT_MODEL CLAUDE_CODE_SESSION_BEGAN_AS_COPY CLAUDE_CODE_PERSONAL_HOOKS_OFF "
                     "CLAUDE_CODE_DISABLE_EXPLORE_PLAN_AGENTS CLAUDE_CODE_EFFORT_LEVEL DISABLE_COMPACT MAX_THINKING_TOKENS")
        os.environ.update(dict.fromkeys(inherited.split(), "old"))
        os.environ.update(Management_Password="secret", EXTRA_API_KEY="secret", SAFE_API_KEY="allowed",
                          SITE_TOKEN="secret", PLATFORM_OPENAI_API_KEY="secret", CLAUDE_CODE_MESSAGING_TOKEN="keep")
        env = prepare(self.new, []).env
        self.assertFalse(set(env.values()) & {"old", "secret"})
        self.assertEqual((env["SAFE_API_KEY"], env["CLAUDE_CODE_MESSAGING_TOKEN"]), ("allowed", "keep"))
        self.assertEqual((env["CHARMER_MANAGED_ID"], env["CHARMER_SESSION_ID"], env["CHARMER_LAUNCH_EPOCH"]), ("new", "new", "1"))
        self.assertEqual(env["ANTHROPIC_BASE_URL"], "http://127.0.0.1:18317")
        self.assertEqual(env["CLAUDE_CODE_RESUME_HINT_COMMAND"], "charmer")
        self.assertEqual(env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "200000")
        for key in ("CHARMER_GATEWAY", "CLAUDE_CODE_DISABLE_FAST_MODE", "CLAUDE_CODE_DISABLE_ACCOUNT_DIALOG",
                    "CLAUDE_CODE_DISABLE_AGENT_VIEW"):
            self.assertEqual(env[key], "1")
        self.assertNotIn("NO_PROXY", env)
        os.environ.update(https_proxy="https://example.invalid", NO_PROXY="localhost,example", no_proxy="local,example")
        plan = prepare(self.new, [])
        self.assertEqual(plan.env["NO_PROXY"], "127.0.0.1,localhost,::1,example,local")
        self.assertEqual(plan.env["NO_PROXY"], plan.env["no_proxy"])
        launch.perform(plan)
        settings = util.read_json(scope.dir_for("new") / "settings.json")
        self.assertEqual(settings["env"]["NO_PROXY"], plan.env["NO_PROXY"])
        self.assertNotIn("secret", settings["env"].values())

    def test_perform_in_recorded_folder(self):
        plan = prepare(Target("resume", session=self.parent, cwd=util.home()), [])
        self.exec.side_effect = lambda *args: self.assertEqual(Path.cwd(), self.cwd)
        launch.perform(plan)
        self.claude.verify.assert_called_once_with()
        self.gateway.ensure.assert_called_once_with(interactive=False)
        self.exec.assert_called_once_with("/owned/client", plan.argv, plan.env)
        saved = util.read_json(util.state_dir() / "records/parent.json")
        self.assertEqual(saved["epoch"], 3)
        self.assertTrue(saved["last_used"])
        self.assertTrue((scope.dir_for("parent") / "settings.json").exists())

    def test_healthy_gateway_applies_before_writing_session_files(self):
        self.gateway.ensure.side_effect = gateway.ensure
        running = gateway.Gateway(1, "ours", None)
        self.enterContext(patch.object(gateway, "find", return_value=running))
        self.enterContext(patch.object(gateway, "_healthy", return_value=True))
        with patch.object(scope, "write", self.gateway.write):
            launch.perform(prepare(self.new, []))
        self.assertEqual(self.gateway.mock_calls, [call.ensure(interactive=False), call.apply(),
                                                  call.write(ANY, ANY, ANY, ANY)])

    def test_missing_project_folder(self):
        self.parent["cwd"] = str(util.home() / "old project")
        with self.assertRaisesRegex(CharmerError, "folder not found: .*old project"):
            launch.perform(prepare(Target("resume", session=self.parent), []))
        self.sessions.save.assert_not_called()
        self.exec.assert_not_called()

    def test_already_running_or_disconnected(self):
        plan = prepare(Target("resume", session=self.parent), [])
        self.sessions.running.return_value = True
        with self.assertRaisesRegex(CharmerError, "running"):
            launch.perform(plan)
        self.sessions.save.assert_not_called()
        launch.perform(prepare(Target("fork", session=self.parent), []))
        self.gateway.reset_mock()
        self.connected.return_value = {}
        with self.assertRaisesRegex(CharmerError, "openai") as caught:
            launch.perform(plan)
        self.assertEqual(caught.exception.fix, "charmer providers sign-in chatgpt")
        self.assertEqual(self.gateway.mock_calls, [])

    def test_a_profile_renamed_or_removed_since_the_plan_is_not_saved_again(self):
        self.parent["profile"] = "mine"
        for change, args in ((profiles.rename, ("mine", "work")), (profiles.remove, ("mine",))):
            for target in (Target(profile="mine", cwd=self.cwd), Target("resume", session=self.parent),
                           Target("fork", session=self.parent)):
                profiles.save("mine", {"lead": "sol"})
                plan = prepare(target, [])
                # It happens as late as it can: when the session is about to be written.
                self.gateway.apply.side_effect = lambda: change(*args)
                with self.subTest(change=change, action=target.action), \
                        self.assertRaisesRegex(CharmerError, "unknown profile: mine"):
                    launch.perform(plan)
                self.assertFalse(scope.dir_for(plan.record["id"]).exists())
                if "work" in profiles.names():
                    profiles.remove("work")
        self.sessions.save.assert_not_called()
        self.exec.assert_not_called()

    def test_exec_failure_cleanup(self):
        def forget(record):
            with self.sessions.lock(record["id"]):
                (util.state_dir() / f"records/{record['id']}.json").unlink()
                shutil.rmtree(scope.dir_for(record["id"]))

        self.sessions.forget.side_effect = forget
        self.exec.side_effect = OSError("client missing")
        for action, sid in (("new", "new"), ("fork", "child"), ("resume", "parent")):
            plan = prepare(self.new if action == "new" else Target(action, session=self.parent), [])
            with self.assertRaisesRegex(CharmerError, "client missing"):
                launch.perform(plan)
            self.assertEqual(scope.dir_for(sid).exists(), action == "resume")
            self.assertEqual((util.state_dir() / f"records/{sid}.json").exists(), action == "resume")

    def test_project_agent_collision(self):
        path = self.cwd / ".claude/agents/unrelated-name.md"
        util.write_private(path, '---\nname: "cm-explorer"\n---\n')
        with self.assertRaisesRegex(CharmerError, "unrelated-name.md"):
            launch.perform(prepare(self.new, []))
        self.sessions.save.assert_not_called()
        util.write_private(path, "---\nname: other\n---\nname: cm-explorer\n")
        launch.perform(prepare(self.new, []))
        self.exec.assert_called_once()

    def test_folder_trust_and_print_mode(self):
        path = util.home() / ".claude.json"
        folder = util.state_dir() / "scopes"
        self.assertTrue(launch.trust_needed())
        for parent in (folder, util.state_dir(), util.home()):
            util.write_json(path, {"projects": {str(parent): {"hasTrustDialogAccepted": True}}})
            self.assertFalse(launch.trust_needed())
        util.write_json(path, {"projects": {str(folder / "other"): {"hasTrustDialogAccepted": True}}})
        self.assertTrue(launch.trust_needed())
        self.new.interactive = True
        confirm = self.enterContext(patch("charmer.tui.confirm", return_value=False))
        launch.perform(prepare(self.new, ["-p", "hello"]))
        confirm.assert_not_called()
        self.run.assert_not_called()
        os.environ.update(CLAUDE_CONFIG_DIR="elsewhere", ANTHROPIC_AUTH_TOKEN="old")
        with self.assertRaisesRegex(CharmerError, "cancelled"):
            launch.perform(prepare(self.new, []))
        confirm.assert_called_once_with("Trust the session folder", ANY, "Open Claude Code")
        self.assertIn("Choose 'Yes, I trust this folder', then type /exit.", confirm.call_args.args[1])
        self.run.assert_not_called()
        confirm.return_value = True
        with self.assertRaisesRegex(CharmerError, "not trusted"):
            launch.perform(prepare(self.new, []))
        self.exec.assert_called_once()
        self.run.assert_called_once()
        args, kwargs = self.run.call_args
        trust = util.state_dir() / "trust-settings.json"
        self.assertEqual(args[0], ["/owned/client", "--settings", str(trust)])
        self.assertEqual(kwargs["cwd"], folder)
        env = kwargs["env"]
        self.assertEqual((env["DISABLE_AUTOUPDATER"], env["DISABLE_UPDATES"]), ("1", "1"))
        self.assertFalse({"CLAUDE_CONFIG_DIR", "ANTHROPIC_AUTH_TOKEN"} & env.keys())
        doc = util.read_json(trust)
        self.assertNotIn("hooks", doc)
        self.assertEqual(doc["permissions"], {"defaultMode": "default"})
        self.assertTrue(doc["apiKeyHelper"].endswith(" token"))
        self.assertIs(doc["disableClaudeAiConnectors"], True)
        self.assertEqual(doc["env"]["ANTHROPIC_BASE_URL"], "http://127.0.0.1:18317")
        self.run.side_effect = lambda *a, **kw: util.write_json(path, {"projects": {str(folder): {"hasTrustDialogAccepted": True}}})
        launch.perform(prepare(self.new, []))
        self.assertEqual(self.exec.call_count, 2)
