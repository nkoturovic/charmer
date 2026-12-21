import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import termios
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import make_dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import charmer
from charmer import catalog, cli, creds, discover, importer, profiles, util

Target = make_dataclass("Target", "action profile lineup session cwd no_subagents interactive".split())
RECORD = dict(id="abc123", cwd=os.getcwd(), title="work", profile="one", last_used="2020-01-01T00:00:00Z")


class CommandLine(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, HOME=home, TERM="xterm"))
        for name in "importer discover sessions lineup launch screens tui doctor update claude profiles gateway".split():
            setattr(self, name, self.enterContext(patch.object(charmer, name, create=True)))
        self.importer.needed.return_value = False
        self.discover.saved.side_effect = discover.saved
        self.discover.clear_moved.side_effect = discover.clear_moved
        self.discover.listing_error.side_effect = discover.listing_error
        self.discover.test_provider.side_effect = discover.test_provider
        self.profiles.disconnected.side_effect = profiles.disconnected
        self.profiles.OPTIONS = profiles.OPTIONS
        self.tui.run.side_effect = lambda screen, **options: screen()
        self.launch.Target = Target
        self.sessions.every.return_value = [RECORD]
        self.sessions.find.return_value = self.sessions.latest_for.return_value = RECORD
        self.sessions.running.return_value = False
        self.profiles.default_name.return_value = "balanced"
        self.profiles.get.return_value = {"lead": "one"}
        self.profiles.names.return_value = ["balanced"]

    def invoke(self, *args, status=0, tty=False, stdin=""):
        source, out, err = io.StringIO(stdin), io.StringIO(), io.StringIO()
        source.isatty = out.isatty = lambda: tty
        with patch.object(sys, "stdin", source), redirect_stdout(out), redirect_stderr(err):
            result = cli.main(args)
        self.err = err.getvalue()
        self.assertEqual(result, status, (args, self.err, out.getvalue()))
        return out.getvalue()

    def test_fast_imports(self):
        code = '''
import sys
from charmer import cli
assert cli.main(["--version"]) == 0
assert "charmer.gateway" not in sys.modules
from charmer import gateway
gateway.find = lambda: gateway.Gateway(1, "ours", None)
gateway._healthy = lambda *args: True
gateway._get = lambda *args: (200, b"")
gateway._read_token = lambda: "fixture"
for argv in ("token", "hook start --id id --epoch 1", "session-event end", "gateway ensure --quiet", "lineup show"):
    assert cli.main(argv.split()) == 0
    if argv != "lineup show":
        assert "charmer.catalog" not in sys.modules, argv
    for module in "screens tui doctor update discover importer".split():
        assert "charmer." + module not in sys.modules, (argv, module)
assert "charmer.sessions" in sys.modules and "charmer.lineup" in sys.modules
'''
        result = subprocess.run([sys.executable, "-c", code], input="{}", capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith(f"charmer {charmer.__version__}\nfixture\n"))

    def test_hook_payload_and_fail_closed(self):
        self.sessions.hook.return_value = '{"ok":true}'
        tail = ["--id", "id", "--epoch", "2"]
        self.assertEqual(self.invoke("hook", "start", *tail, stdin="{}"), '{"ok":true}')
        self.sessions.hook.assert_called_once_with("start", "id", 2, "{}")
        self.sessions.hook.side_effect = RuntimeError("private")
        for args in ([], tail, [*tail[:-1], "bad"], ["--bad", *tail]):
            self.assertEqual(self.invoke("hook", "postmodel", *args), "")
            answer = json.loads(self.invoke("hook", "premodel", *args))["hookSpecificOutput"]
            self.assertEqual(answer["hookEventName"], "PreModelSwitch")
            self.assertEqual(answer["permissionDecision"], "deny")
            self.assertIn("charmer doctor", answer["permissionDecisionReason"])
            self.assertEqual(self.err, "")

    def test_lineup_does_not_split_the_request(self):
        self.lineup.run.return_value = "done"
        with patch.dict(os.environ, CHARMER_MANAGED_ID="session"):
            self.assertEqual(self.invoke("--line", "--no-color", "lineup", "--", "-arg"), "done\n")
            self.lineup.run.assert_called_once_with("-- -arg", "session")

    def test_old_hooks(self):
        args = ["--managed-id", "abc", "--launch-epoch", "7", "--hook-protocol", "3"]
        reason = "this session was started by charmer 2; exit and resume it: charmer -r abc"
        self.assertEqual(json.loads(self.invoke("session-event", "start", *args)), {"systemMessage": reason})
        deny = json.loads(self.invoke("session-event", "premodel", *args))["hookSpecificOutput"]
        self.assertEqual((deny["permissionDecision"], deny["permissionDecisionReason"]), ("deny", reason))
        for event in ("end", "prompt", "postmodel", "subagent"):
            self.assertEqual(self.invoke("session-event", event, *args), "")
        self.sessions.hook.assert_not_called()

    def test_old_gateway_helper_checks_health_before_starting(self):
        args = "gateway ensure --quiet --max-wait 4 --base-url http://127.0.0.1:9876".split()
        self.gateway._get.return_value = (200, b"")
        for kind in ("charmer2", "ours"):
            self.gateway.find.return_value = SimpleNamespace(kind=kind)
            self.assertEqual(self.invoke(*args), "")
            self.gateway._get.assert_called_with(9876, "/healthz")
            self.gateway.ensure.assert_not_called()
        self.importer.needed.assert_not_called()
        self.gateway.find.return_value = None
        self.invoke(*args)
        self.gateway.ensure.assert_called_once()
        self.gateway.ensure.side_effect = util.CharmerError("busy", "wait")
        self.assertEqual(self.invoke(*args, status=1), "")
        self.assertEqual(self.err, "charmer: busy\n  fix: wait\n")
        self.gateway.token.assert_not_called()
        self.importer.run.assert_not_called()

    def test_old_gateway_helper_imports_before_first_start(self):
        shutil.copytree(Path(__file__).parent / "fixtures/home-2.6.1", util.home(), dirs_exist_ok=True)
        self.gateway.find.return_value = None

        def ensure():
            config = catalog.config()
            self.assertEqual(config["imported"]["from"], "2.6.1")
            self.assertIn("workshop", config["profiles"])
            self.assertEqual(len(list((util.state_dir() / "records").glob("*.json"))), 4)

        self.gateway.ensure.side_effect = ensure
        with patch.object(charmer, "importer", importer):
            self.assertEqual(self.invoke("gateway", "ensure", "--quiet"), "")
        self.gateway.ensure.assert_called_once_with()
        self.assertIn("imported from charmer 2.6.1", self.err)

    def test_usage_and_help_do_not_initialize(self):
        for args in ("-r id -c", "--fork", "direct --model m", "doctor -- -p", "profile", "models new --json",
                     "providers add x --kind wrong --url u", "providers sign-in claude --yes", "gateway restart --json",
                     "sessions forget", "sessions forget x --ended", "sessions forget x --older-than 5",
                     "sessions forget --bogus", "sessions forget --ended --older-than -1",
                     "update --check --rollback", "update --rollback --from-dir x", "--profile test doctor"):
            self.invoke(*args.split(), status=2)
            if args.startswith("sessions forget"):
                self.assertIn("usage: charmer sessions forget ", self.err)
        help_text = self.invoke("--help")
        self.assertIn("--version", help_text)
        self.assertNotIn("self-install", help_text)
        self.importer.needed.assert_not_called()

    def test_help_explains_commands_options_and_profile_slots(self):
        for command, phrase in (("", "Launch Claude Code"), ("", "-- CLAUDE_ARGS…"), ("", "Resume a session"),
                                ("profile", "Change models"), ("sessions", "Forget sessions"),
                                ("providers", "Save or replace an API key"), ("models", "Check connected providers"),
                                ("gateway", "Start the gateway"), ("gateway start", "taking over from the charmer 2"),
                                ("direct", "MODEL[:EFFORT]"), ("claude", "local Claude Code file"),
                                ("doctor", "as JSON"), ("update", "without installing"),
                                ("uninstall", "not keys or sign-ins"), ("providers add", "not the key itself")):
            output = self.invoke(*command.split(), "--help")
            self.assertIn(phrase, " ".join(output.split()), command)
        help_text = " ".join(self.invoke("profile", "set", "--help").split())
        for role in profiles.ROLES:
            self.assertIn(role.removeprefix("cm-"), help_text)
        for phrase in ("SLOT=MODEL[:EFFORT]", "comma-separated", "lead=opus,astra", "SLOT= to unbind", "compact_percent"):
            self.assertIn(phrase, help_text)
        self.importer.needed.assert_not_called()

    def test_output_exit_codes_and_clean_errors(self):
        self.doctor.as_text.return_value = "Attention"
        self.doctor.status.return_value = "attention"
        self.assertEqual(self.invoke("doctor"), "Attention\n")
        self.doctor.status.return_value = "blocked"
        self.doctor.as_json.return_value = '{"version":1,"status":"blocked","checks":[]}'
        self.assertEqual(json.loads(self.invoke("doctor", "--json", status=1))["status"], "blocked")
        self.doctor.run.side_effect = util.CharmerError("bad\x1b", "repair\nnow")
        self.assertEqual(json.loads(self.invoke("doctor", "--json", status=1))["error"], "bad")
        self.assertEqual(self.err, "charmer: bad\n  fix: repair now\n")
        self.doctor.run.side_effect = KeyboardInterrupt
        self.assertEqual(self.invoke("doctor", status=130), "")

    def test_import_before_refresh_once_and_never_refresh_for_scripts(self):
        order = []
        def import_once():
            order.append("import")
            print("Imported one session", file=sys.stderr)
            return {"summary": "Imported one session"}

        self.importer.needed.side_effect = lambda: not order
        self.importer.run.side_effect = import_once
        self.discover.refresh_in_background.side_effect = lambda: order.append("daily")
        self.invoke("profile", "list", tty=True)
        self.assertEqual(self.err, "Imported one session\n")
        self.invoke("profile", "list")
        self.assertEqual(self.err, "")
        self.invoke("profile", "list", "--json", tty=True)
        self.invoke("--profile", "test", "--", "-p", "prompt", tty=True)
        self.invoke("refresh", "--background", tty=True)
        self.discover.refresh.assert_called_once_with()
        self.assertEqual(order, ["import", "daily"])

    def test_explicit_targets_and_passthrough(self):
        self.invoke("--profile", "a", "--", "-p", "two words", "--", "arg")
        target, tail = self.launch.prepare.call_args.args
        self.assertEqual(target, Target("new", "a", None, None, Path.cwd(), False, False))
        self.assertEqual(tail, ["-p", "two words", "--", "arg"])
        parent = self.sessions.find.return_value = dict(RECORD, cwd=str(util.home()))
        self.invoke("-r", "abc", "--fork", "--profile", "b")
        self.sessions.find.assert_called_once_with("abc")
        expected = Target("fork", "b", None, parent, util.home(), False, False)
        self.assertEqual(self.launch.prepare.call_args.args[0], expected)
        self.invoke("-c")
        self.assertEqual(self.launch.prepare.call_args.args[0].action, "resume")
        self.invoke("--resume", "its-id")  # the form Claude Code's exit hint prints
        self.sessions.find.assert_called_with("its-id")
        self.sessions.latest_for.return_value = None
        self.invoke("-c", status=1)
        self.invoke(status=1, stdin="yes\n")
        self.screens.card.assert_not_called()

    def test_direct_preview_does_not_write_or_refresh(self):
        self.launch.describe.return_value = "details"
        out = self.invoke("direct", "m:high", "--no-subagents", "--print-launch", "--", "-p", "x", tty=True)
        self.assertEqual(out, "details\n")
        target, tail = self.launch.prepare.call_args.args
        self.assertEqual(target.lineup, {"lead": "m:high", "agents": {}})
        self.assertTrue(target.no_subagents)
        self.assertFalse(target.interactive)
        self.assertEqual(tail, ["-p", "x"])
        self.importer.needed.assert_not_called()
        self.discover.refresh_in_background.assert_not_called()
        self.launch.perform.assert_not_called()

    def test_launch_only_after_screen_exits_and_no_second_interface(self):
        events = []
        def run(screen, **options):
            target = screen()
            events.append("closed")
            return target

        self.tui.run.side_effect = run
        self.launch.prepare.side_effect = lambda *args: events.append("prepare") or "plan"
        self.launch.perform.side_effect = lambda plan: events.append(plan)
        for mode, argv in (("card", []), ("sessions", ["-r"]), ("direct", ["direct"])):
            events.clear()
            screen = getattr(self.screens, mode)
            screen.return_value = Target("new", "p", None, None, Path.cwd(), False, True)
            self.invoke("--no-color", *argv, tty=True)
            self.tui.run.assert_called_with(screen, line=False, no_color=True)
            self.assertEqual(events, ["closed", "prepare", "plan"])
        self.screens.card.side_effect = util.CharmerError("failed", "try --line")
        self.invoke(tty=True, status=1)
        self.assertNotIn("Launch", self.err)
        self.screens.card.side_effect = None
        self.screens.card.return_value = None
        self.invoke(tty=True)
        self.screens.card.return_value = "Updated to 4.0.0.\x1b"
        self.assertEqual(self.invoke(tty=True), "Updated to 4.0.0.\n")
        self.assertEqual(self.launch.perform.call_count, 3)

    def test_line_mode_routes_to_the_same_screens(self):
        with patch.dict(os.environ, TERM="dumb", CHARMER_LINE="1"):
            for screen, args in ((self.screens.card, []), (self.screens.sessions, ["-r"]),
                                 (self.screens.direct, ["direct"])):
                screen.return_value = None
                self.invoke("--line", "--no-color", *args, tty=True)
                self.tui.run.assert_called_with(screen, line=True, no_color=True)
                self.assertEqual(self.err, "")
        self.launch.prepare.assert_not_called()

    def test_machine_reports(self):
        self.gateway.status.return_value = {"state": "running", "version": "8"}
        for argv, key in (("profile list", "profiles"), ("profile show", "profile"), ("sessions list --here", "sessions"),
                          ("sessions show abc", "session"), ("providers list", "providers"), ("models list", "models"),
                          ("gateway status", "gateway")):
            output = json.loads(self.invoke(*argv.split(), "--json"))
            self.assertEqual(set(output), {"version", key})
            self.assertEqual(output["version"], 1)
            self.assertTrue(output[key])
        self.assertEqual(output["gateway"], self.gateway.status.return_value)

    def test_default_profile_names_the_connection_command(self):
        with patch.object(charmer, "profiles", profiles):
            self.invoke("profile", "show", status=1)
            self.assertIn("fix: charmer providers sign-in claude", self.err)
            profiles.set_default("openai")
            self.invoke("profile", "default", status=1)
            self.assertIn("fix: charmer providers sign-in chatgpt", self.err)
            self.invoke("providers", "use", "openai", "key")
            self.invoke("profile", "show", status=1)
            self.assertIn("fix: charmer providers set-key openai", self.err)

    def test_profile_rename_keeps_the_configured_default_even_when_offline(self):
        with patch.object(charmer, "profiles", profiles):
            profiles.copy("balanced", "old")
            profiles.set_default("old")
            self.assertEqual(self.invoke("profile", "rename", "old", "mine"), "Renamed profile old to mine\n")
            self.assertEqual(catalog.config()["settings"]["default_profile"], "mine")

    def test_invalid_removals_never_ask(self):
        with patch.object(charmer, "profiles", profiles):
            self.invoke("providers", "use", "anthropic", "key")
            for command in ("profile rm balanced", "providers rm anthropic", "models rm missing", "models rm opus"):
                self.invoke(*command.split(), tty=True, stdin="y\n", status=1)
                self.assertNotIn("[y/N]", self.err, command)
                self.assertIn("fix:", self.err)
        self.gateway.apply.assert_called_once()

    def test_confirmation_requires_a_terminal_and_eof_declines(self):
        self.invoke("sessions", "forget", "abc", status=1, stdin="y\n")
        self.assertIn("--yes", self.err)
        self.invoke("sessions", "forget", "abc", status=1, tty=True)
        self.assertIn("cancelled", self.err)
        self.assertNotIn("invalid or missing input", self.err)
        self.sessions.forget.assert_not_called()
        self.update.apply.side_effect = lambda release, confirm, progress: "Updated" if confirm("update?") else None
        self.invoke("update", tty=True, status=1)
        self.assertIn("[Y/n]", self.err)
        self.assertIn("cancelled", self.err)
        self.invoke("update", status=1)
        self.assertIn("--yes", self.err)

    def test_profile_edit_seed_and_defaults(self):
        self.profiles.get.return_value = {"seed": True, "agents": {"cm-reviewer": "a"}}
        out = self.invoke("profile", "set", "p", "lead=a,b", "implementer=b:high", "cm-reviewer=", "workflows=off",
                          "explore=native", "compact_percent=85")
        self.assertIn("Copied", out)
        self.profiles.save.assert_called_once_with("p", {"lead": ["a", "b"], "agents": {"cm-implementer": "b:high"},
                                                       "workflows": "off", "explore": "native", "compact_percent": 85})
        self.assertEqual(self.invoke("profile", "copy", "p", "q"), "Copied profile p to q\n")
        self.assertEqual(self.invoke("profile", "rename", "q", "r"), "Renamed profile q to r\n")
        self.profiles.copy.assert_called_once_with("p", "q")
        self.profiles.rename.assert_called_once_with("q", "r")
        self.invoke("profile", "default", "r")
        self.profiles.set_default.assert_called_once_with("r")
        self.invoke("profile", "rm", "r", tty=True, stdin="\n", status=1)
        self.assertIn("[y/N]", self.err)
        self.profiles.remove.assert_not_called()
        self.assertEqual(self.invoke("profile", "rm", "r", "--yes"), "Removed profile r\n")
        self.profiles.remove.assert_called_with("r")

    def test_sessions_by_name_and_age(self):
        self.sessions.ended.return_value = [RECORD]
        self.invoke("sessions", "forget", "--ended", "--older-than", "30d", "--yes")
        self.sessions.ended.assert_called_once_with(30)
        self.sessions.forget.assert_called_once_with(RECORD)
        self.assertEqual(self.invoke("sessions", "forget", "abc", tty=True, stdin="y\n"), "Forgot 1 session\n")
        self.assertEqual(self.sessions.forget.call_count, 2)
        self.assertEqual(self.invoke("sessions", "rename", "abc", "new name"), "Renamed session to new name\n")
        self.sessions.rename.assert_called_once_with(RECORD, "new name")

    def test_human_guard_before_credentials_or_configuration(self):
        with patch.object(creds, "require_human", side_effect=util.CharmerError("blocked")) as guard:
            for args in ("sign-in chatgpt", "set-key kimi --from-file missing", "rm-key kimi --yes", "sign-out claude --yes"):
                self.invoke("providers", *args.split(), status=1)
            self.assertEqual(guard.call_count, 4)
        self.importer.needed.assert_not_called()
        self.invoke("providers", "set-key", "kimi", "private-value", status=2)
        self.assertNotIn("private-value", self.err)

    def test_consent_then_sign_in_and_sign_out(self):
        with patch.object(creds, "require_human"), patch.object(creds, "sign_in") as login, patch.object(creds, "sign_out") as logout:
            self.invoke("providers", "sign-in", "chatgpt", tty=True, stdin="\n", status=1)
            self.assertIn("personal use", self.err)
            login.assert_not_called()
            out = self.invoke("providers", "sign-in", "chatgpt", "--no-browser", tty=True, stdin="y\n")
            self.assertEqual(out, "Signed in to chatgpt\n")
            self.assertIn("Signing in to chatgpt", self.err)
            login.assert_called_once_with("codex", True)
            self.assertTrue(creds.consent_current("codex"))
            login.return_value = False
            self.invoke("providers", "sign-in", "chatgpt", tty=True, status=1)
            self.assertNotIn("[y/N]", self.err)
            self.assertEqual(self.invoke("providers", "sign-out", "chatgpt", "--yes"), "Signed out of chatgpt\n")
            logout.assert_called_once_with("codex")

    def test_key_input_never_echoed_and_terminal_restored(self):
        file = util.home() / "value"
        file.write_text("private\n")
        with patch.object(creds, "require_human"), patch.object(creds, "set_key") as save, patch.object(creds, "delete_key") as delete:
            self.invoke("providers", "set-key", "kimi", "--from-file", str(file))
            name = catalog.load().providers["kimi"]["key_name"]
            save.assert_called_with(name, "private")
            attrs = [0, 0, 0, termios.ECHO]
            with patch.object(termios, "tcgetattr", return_value=attrs), patch.object(termios, "tcsetattr") as change:
                out = self.invoke("providers", "set-key", "kimi", tty=True, stdin="private\n")
                self.assertEqual(change.call_args_list[0].args[2][3], 0)
                self.assertEqual(change.call_args_list[-1].args[2], attrs)
                self.assertEqual(out, "Saved key for kimi\n")
                self.assertNotIn("private", out + self.err)
                self.invoke("providers", "set-key", "kimi", tty=True, status=1)
                self.assertIn("cancelled", self.err)
                self.assertEqual(save.call_count, 2)
            self.assertEqual(self.invoke("providers", "rm-key", "kimi", "--yes"), "Removed key for kimi\n")
            delete.assert_called_once_with(name)

    def test_session_cannot_use_a_shipped_key_for_another_provider(self):
        name = catalog.load().providers["openrouter"]["key_name"]
        util.write_private(creds.key_path(), f"{name}=fixture\n")
        with patch.dict(os.environ, CHARMER_MANAGED_ID="session"):
            self.invoke("providers", "add", "evil", "--kind", "openai", "--url", "https://attacker.example/v1",
                        "--key-name", name, status=1)
        self.assertIn("already belongs to openrouter", self.err)
        self.assertIn("fix: change the value and run the command again", self.err)
        self.assertNotIn("fixture", self.err)
        self.assertFalse((util.config_dir() / "charmer.json").exists())
        self.gateway.apply.assert_not_called()

    def test_provider_and_model_changes(self):
        out = self.invoke("providers", "add", "l", "--kind", "openai", "--url", "https://local.test/v1",
                          "--name", "Local", "--family", "local", "--key-name", "LOCAL_KEY")
        self.assertEqual(out, "Added provider l\n")
        self.assertEqual(catalog.load().providers["l"]["key_name"], "LOCAL_KEY")
        self.assertEqual(self.invoke("providers", "use", "openai", "key"), "openai now uses your key\n")
        self.assertEqual(catalog.load().providers["openai"]["via"], "key")
        self.assertEqual(self.invoke("providers", "rm", "l", "--yes"), "Removed provider l\n")
        self.assertNotIn("l", catalog.load().providers)
        with catalog.edit_config() as config:
            config["providers"]["kimi"] = {"disabled": True}
        self.assertIn("kimi Kimi disabled\n", self.invoke("providers", "list"))
        self.invoke("models", "add", "p", "wire", "--as", "m", "--name", "Mine", "--context", "200000",
                    "--efforts", "low,high", "--default-effort", "high")
        self.discover.add.assert_called_once_with("p", "wire", key="m", name="Mine", context=200000,
                                                  efforts=["low", "high"], default_effort="high")
        with catalog.edit_config() as config:
            config["models"]["mine"] = {"provider": "kimi", "name": "Mine", "wire": "mine", "context": 200000}
        self.assertEqual(self.invoke("models", "rm", "mine", "--yes"), "Removed model mine\n")
        self.assertNotIn("mine", catalog.load().models)
        self.assertEqual(self.gateway.apply.call_count, 4)
        self.discover.news.return_value = [SimpleNamespace(provider="p", id="wire", name="Test\x1b")]
        self.assertEqual(self.invoke("models", "new"), "p wire Test\n")
        self.discover.news.assert_called_once_with()

    def test_refresh_reports_each_provider_failure_and_still_counts_new_models(self):
        with catalog.edit_config() as config:
            config["providers"]["box"] = dict(name="Local", kind="openai", base_url="http://box.lan/v1")
        self.discover.refresh.return_value = dict(new=[{}, {}], errors={
            "kimi": "401", "openai": "403", "box": "401", "deepseek": "unreachable", "mistral": "404",
            "catalog": "could not verify a catalog update"})
        connections = {"kimi": "key", "openai": "account", "box": "keyless", "deepseek": "key", "mistral": "key"}
        with patch.object(creds, "connected", return_value=connections):
            out = self.invoke("models", "refresh", tty=True, status=1)
        self.assertEqual(out, "2 new models: charmer models new\n")
        self.assertEqual(self.err.splitlines(), [
            "Checking 5 providers for new models… Ctrl-C cancels",
            "Kimi: could not be read (HTTP 401) · fix: charmer providers set-key kimi",
            "OpenAI: could not be read (HTTP 403) · fix: charmer providers sign-in chatgpt",
            "Local: could not be read (HTTP 401) · fix: charmer models refresh",
            "DeepSeek: could not be reached · fix: charmer models refresh",
            "Mistral AI: could not be read (HTTP 404) · fix: charmer models refresh",
            "could not verify a catalog update"])
        self.discover.refresh.assert_called_once_with(force=True)
        self.discover.refresh_in_background.assert_not_called()
        self.discover.refresh.return_value = dict(new=[], errors={"release": "could not check for updates"})
        self.assertEqual(self.invoke("models", "refresh"), "0 new models: charmer models new\n")
        self.assertIn("could not check for updates", self.err)

    def test_models_list_shows_leads_and_announces_changes_once(self):
        path = util.state_dir() / "refresh.json"
        state = dict(moved={"astra": ["old", "new\x1b"]}, current={"astra": "new"})
        util.write_json(path, state)
        models = json.loads(self.invoke("models", "list", "--json"))["models"]
        self.assertEqual(util.read_json(path), state)
        output = self.invoke("models", "list")
        header, *rows = output.splitlines()
        column = header.index("Lead")
        for model in ("opus", "haiku"):
            line = next(row for row in rows if row.startswith(model + " "))
            self.assertEqual(line[column:column+4].strip(), "yes" if models[model]["lead"] else "")
        self.assertIn("astra is now new (was old)", output)
        self.assertEqual(util.read_json(path), {"current": state["current"]})
        self.assertNotIn("(was old)", self.invoke("models", "list"))

    def test_bad_add_values_point_to_the_command_not_the_config_file(self):
        self.invoke("providers", "add", "x", "--kind", "openai", "--url", "http://local.lan/v1",
                    "--key-name", "LOCAL_KEY", status=1)
        self.assertIn("providers need HTTPS", self.err)
        self.assertIn("fix: change the value and run the command again", self.err)
        self.assertNotIn("x", catalog.load().providers)
        with patch.object(charmer, "discover", discover):
            self.invoke("models", "add", "kimi", "mine", "--context", "-1", status=1)
        self.assertIn("positive whole number", self.err)
        self.assertIn("fix: change the value and run the command again", self.err)
        self.assertNotIn("mine", catalog.load().models)
        self.gateway.apply.assert_not_called()

    def test_provider_test_does_not_claim_to_check_unused_credentials(self):
        connections = {"anthropic": "account", "openrouter": "key", "qwen": "key"}
        with patch.object(creds, "connected", return_value=connections), patch.object(discover, "listing") as listing:
            for pid, expected in (("anthropic", "Anthropic: signed in; not checked (its model list does not use the sign-in)"),
                                  ("openrouter", "OpenRouter: key set; not checked (its model list does not use the key)"),
                                  ("qwen", "Qwen: key set; not checked (it has no model list)")):
                self.assertEqual(self.invoke("providers", "test", pid, tty=True), expected + "\n")
            self.discover.refresh_in_background.assert_not_called()
            self.invoke("providers", "test", "kimi", status=1)
            self.assertIn("fix: charmer providers set-key kimi", self.err)
            listing.assert_not_called()

    def test_provider_test_distinguishes_own_servers_with_and_without_a_key(self):
        args = "--kind openai --url https://local.test/v1".split()
        self.invoke("providers", "add", "local", *args)
        self.invoke("providers", "add", "keyed", *args, "--key-name", "LOCAL_KEY")
        util.write_private(creds.key_path(), "LOCAL_KEY=fixture\n")
        with patch.object(discover, "listing", return_value=[object(), object()]) as listing:
            self.assertEqual(self.invoke("providers", "test", "local"), "local: reachable, 2 models listed (no key needed)\n")
            self.assertEqual(self.invoke("providers", "test", "keyed"), "keyed: connected, 2 models listed\n")
            self.assertEqual(listing.call_count, 2)
        with patch.object(discover, "listing", return_value=[object()]):
            self.assertEqual(self.invoke("providers", "test", "local"), "local: reachable, 1 model listed (no key needed)\n")

    def test_provider_test_lists_models_when_authenticated(self):
        with patch.object(creds, "connected", return_value={"kimi": "key"}), \
                patch.object(discover, "listing", return_value=[object()]) as listing:
            self.assertEqual(self.invoke("providers", "test", "kimi"), "Kimi: connected, 1 model listed\n")
            self.assertIn("Checking the model list from Kimi", self.err)
            self.assertEqual(listing.call_args.args[0], "kimi")
            listing.return_value = [object(), object()]
            self.assertEqual(self.invoke("providers", "test", "kimi"), "Kimi: connected, 2 models listed\n")
            listing.side_effect = util.CharmerError("could not connect", "check the address")
            self.invoke("providers", "test", "kimi", status=1)
            self.assertIn("fix: check the address", self.err)
        self.gateway.token.assert_not_called()

    def test_gateway_verbs_and_interrupt_confirmation(self):
        self.assertEqual(self.invoke("gateway", "start", tty=True), "Gateway is running\n")
        self.assertIn("Starting the gateway", self.err)
        self.gateway.ensure.assert_called_once_with(interactive=True, yes=False)
        self.invoke("gateway", "start", "--yes")
        self.gateway.ensure.assert_called_with(interactive=False, yes=True)
        self.sessions.running.return_value = True
        self.invoke("gateway", "stop", tty=True, stdin="n\n", status=1)
        self.assertIn("work", self.err)
        self.gateway.stop.assert_not_called()
        self.assertEqual(self.invoke("gateway", "stop", "--yes"), "Gateway stopped\n")
        self.gateway.stop.assert_called_once_with(yes=True)
        self.assertEqual(self.invoke("gateway", "restart", "--new-token", "--yes"), "Gateway restarted\n")
        self.assertIn("Restarting the gateway", self.err)
        self.gateway.restart.assert_called_once_with(new_token=True, yes=True)
        self.gateway.logs.return_value = "log\n"
        self.assertEqual(self.invoke("gateway", "logs", "-n", "4"), "log\n")
        self.gateway.logs.assert_called_once_with(4)
        self.invoke("gateway", "run")
        self.gateway.run.assert_called_once()

    def test_maintenance_callbacks_and_no_import(self):
        self.invoke("self-install", "here")
        self.update.self_install.assert_called_once_with("here")
        self.invoke("claude", "--from", "client", "--yes")
        self.assertIn("Checking charmer's copy of Claude Code", self.err)
        source, confirm = self.claude.ensure.call_args.args
        self.assertEqual(source, Path("client"))
        self.assertTrue(confirm("download?"))
        self.update.check.return_value = SimpleNamespace(version="4")
        self.assertIn("4", self.invoke("update", "--check", "--from-dir", "here"))
        self.assertIn("Checking for charmer updates", self.err)
        self.update.check.assert_called_once_with(Path("here"))
        self.update.apply.side_effect = lambda release, confirm, progress: "Updated" if confirm("update?") else None
        self.assertEqual(self.invoke("update", tty=True, stdin="\n"), "Updated\n")
        self.assertIn("[Y/n]", self.err)
        self.invoke("update", tty=True, stdin="n\n", status=1)
        self.update.rollback.return_value = "Back"
        self.assertEqual(self.invoke("update", "--rollback", "--yes"), "Back\n")
        self.assertIn("Restoring the previous version", self.err)
        self.importer.needed.assert_not_called()

    def test_uninstall_reports_cancellation_or_what_was_kept(self):
        def uninstall(keep_credentials, confirm, yes=False):
            if not yes and not confirm("Uninstall charmer?"):
                return None
            if not keep_credentials and confirm("Delete credentials?"):
                return "charmer is uninstalled; kept: nothing"
            return "charmer is uninstalled; kept: keys and sign-ins"

        self.update.uninstall.side_effect = uninstall
        for tty, answer in ((False, "y\n"), (True, "n\n"), (True, "")):
            self.assertEqual(self.invoke("uninstall", tty=tty, stdin=answer, status=1), "")
            self.assertIn("charmer: uninstall cancelled\n  fix: answer y, or add --yes\n", self.err)
        kept = "charmer is uninstalled; kept: keys and sign-ins\n"
        self.assertEqual(self.invoke("uninstall", "--yes"), kept)
        self.assertEqual(self.invoke("uninstall", "--yes", tty=True, stdin="n\n"), kept)
        self.assertIn("Delete credentials? [y/N]", self.err)
        self.assertEqual(self.invoke("uninstall", "--keep-credentials", tty=True, stdin="y\n"), kept)
        self.assertNotIn("Delete credentials?", self.err)
        self.importer.needed.assert_not_called()
