import io
import json
import os
import subprocess
import sys
import tempfile
import termios
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import make_dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import call, patch

import charmer
from charmer import catalog, cli, creds, util

Target = make_dataclass("Target", "action profile lineup session cwd no_subagents interactive".split())
RECORD = dict(id="abc123", cwd=os.getcwd(), title="work", last_used="2020-01-01T00:00:00Z")


class CommandLine(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, HOME=home, TERM="xterm"))
        for name in "importer discover sessions lineup launch screens tui doctor update claude profiles gateway".split():
            setattr(self, name, self.enterContext(patch.object(charmer, name, create=True)))
        self.importer.needed.return_value = False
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
        self.sessions.hook.return_value = ('{"ok":true}', 0)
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
        self.gateway.find.return_value = None
        self.invoke(*args)
        self.gateway.ensure.assert_called_once()
        self.gateway.ensure.side_effect = util.CharmerError("busy", "wait")
        self.assertEqual(self.invoke(*args, status=1), "")
        self.assertEqual(self.err, "charmer: busy\n  fix: wait\n")
        self.gateway.token.assert_not_called()
        self.importer.needed.assert_not_called()

    def test_usage_and_help_do_not_initialize(self):
        for args in ("-r id -c", "--fork", "direct --model m", "doctor -- -p", "profile", "models new --json",
                     "providers add x --kind wrong --url u", "providers sign-in claude --yes", "gateway restart --json",
                     "sessions forget", "sessions forget x --ended", "sessions forget x --older-than 5",
                     "update --check --rollback", "update --rollback --from-dir x", "--profile test doctor"):
            self.invoke(*args.split(), status=2)
        help_text = self.invoke("--help")
        self.assertIn("--version", help_text)
        self.assertNotIn("self-install", help_text)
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
        self.assertEqual(self.launch.perform.call_count, 3)

    def test_missing_screen_module_uses_line_mode(self):
        with patch.dict(charmer.__dict__), patch.dict(sys.modules, {"charmer.screens": None}):
            del charmer.screens
            self.invoke(tty=True, stdin="n\n", status=1)
            self.assertIn("Launch balanced? [Y/n]", self.err)
            self.launch.prepare.assert_not_called()

    def test_line_mode_card_and_numbered_session(self):
        self.invoke("--line", tty=True, stdin="\n")
        self.assertIn("Launch balanced? [Y/n]", self.err)
        self.assertEqual(self.launch.prepare.call_args.args[0].profile, "balanced")
        with patch.dict(os.environ, CHARMER_LINE="1"):
            self.invoke("-r", tty=True, stdin="1\n")
            self.assertIn("1. work", self.err)
            self.assertEqual(self.launch.prepare.call_args.args[0].session, RECORD)
        with patch.dict(os.environ, TERM="dumb"):
            self.invoke("direct", tty=True, stdin="one\n")
            self.assertIn("TERM=xterm-256color", self.err)
        self.screens.card.assert_not_called()
        self.screens.sessions.assert_not_called()
        self.screens.direct.assert_not_called()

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

    def test_profile_edit_seed_and_defaults(self):
        self.profiles.get.return_value = {"seed": True, "agents": {"cm-reviewer": "a"}}
        out = self.invoke("profile", "set", "p", "lead=a,b", "implementer=b:high", "cm-reviewer=", "workflows=off",
                          "explore=native", "compact_percent=85")
        self.assertIn("Copied", out)
        self.profiles.save.assert_called_once_with("p", {"lead": ["a", "b"], "agents": {"cm-implementer": "b:high"},
                                                       "workflows": "off", "explore": "native", "compact_percent": 85})
        self.invoke("profile", "copy", "p", "q")
        self.invoke("profile", "rename", "q", "r")
        self.assertEqual(self.profiles.copy.call_args_list, [call("p", "q"), call("q", "r")])
        self.profiles.remove.assert_called_once_with("q")
        self.invoke("profile", "default", "r")
        self.profiles.set_default.assert_called_once_with("r")
        self.invoke("profile", "rm", "r", tty=True, stdin="\n", status=1)
        self.assertIn("[y/N]", self.err)
        self.profiles.remove.assert_called_once()
        self.invoke("profile", "rm", "r", "--yes")
        self.profiles.remove.assert_called_with("r")

    def test_sessions_by_name_and_age(self):
        self.sessions.ended.return_value = [RECORD]
        self.invoke("sessions", "forget", "--ended", "--older-than", "30d", "--yes")
        self.sessions.ended.assert_called_once_with(30)
        self.sessions.forget.assert_called_once_with(RECORD)
        self.invoke("sessions", "forget", "abc", tty=True, stdin="y\n")
        self.assertEqual(self.sessions.forget.call_count, 2)
        self.invoke("sessions", "rename", "abc", "new name")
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
            self.invoke("providers", "sign-in", "chatgpt", "--no-browser", tty=True, stdin="y\n")
            login.assert_called_once_with("codex", True)
            self.assertTrue(creds.consent_current("codex"))
            login.return_value = False
            self.invoke("providers", "sign-in", "chatgpt", tty=True, status=1)
            self.assertNotIn("[y/N]", self.err)
            self.invoke("providers", "sign-out", "chatgpt", "--yes")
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
                self.assertNotIn("private", out + self.err)
            self.invoke("providers", "rm-key", "kimi", "--yes")
            delete.assert_called_once_with(name)

    def test_provider_and_model_changes(self):
        self.invoke("providers", "add", "l", "--kind", "openai", "--url", "https://local.test/v1", "--name", "Local",
                    "--family", "local", "--key-name", "LOCAL_KEY")
        self.assertEqual(catalog.load().providers["l"]["key_name"], "LOCAL_KEY")
        self.invoke("providers", "use", "openai", "key")
        self.assertEqual(catalog.load().providers["openai"]["via"], "key")
        self.invoke("providers", "rm", "l", "--yes")
        self.assertNotIn("l", catalog.load().providers)
        self.invoke("models", "add", "p", "wire", "--as", "m", "--name", "Mine", "--context", "200000",
                    "--efforts", "low,high", "--default-effort", "high")
        self.discover.add.assert_called_once_with("p", "wire", key="m", name="Mine", context=200000,
                                                  efforts=["low", "high"], default_effort="high")
        with catalog.edit_config() as config:
            config["models"]["mine"] = {"provider": "kimi", "name": "Mine", "wire": "mine", "context": 200000}
        self.invoke("models", "rm", "mine", "--yes")
        self.assertNotIn("mine", catalog.load().models)
        self.assertEqual(self.gateway.apply.call_count, 4)
        self.discover.news.return_value = [SimpleNamespace(provider="p", id="wire", name="Test\x1b")]
        self.invoke("models", "refresh")
        self.assertEqual(self.invoke("models", "new"), "p wire Test\n")
        self.discover.refresh.assert_called_once_with(force=True)
        self.discover.news.assert_called_once_with()

    def test_provider_test_lists_models_and_refuses_keyed_http(self):
        self.invoke("providers", "add", "x", "--kind", "openai", "--url", "http://local.lan/v1",
                    "--key-name", "LOCAL_KEY", status=1)
        self.assertIn("providers need HTTPS", self.err)
        self.assertNotIn("x", catalog.load().providers)
        self.discover.listing.return_value = [object(), object()]
        with patch.object(creds, "connected", return_value={"kimi": "key"}):
            self.assertEqual(self.invoke("providers", "test", "kimi"), "Kimi: connected, 2 models listed\n")
            self.assertEqual(self.discover.listing.call_args.args[0], "kimi")
            self.discover.listing.side_effect = util.CharmerError("could not connect", "check the address")
            self.invoke("providers", "test", "kimi", status=1)
            self.assertIn("fix: check the address", self.err)
        self.gateway.token.assert_not_called()

    def test_gateway_verbs_and_interrupt_confirmation(self):
        self.invoke("gateway", "start", tty=True)
        self.gateway.ensure.assert_called_once_with(interactive=True)
        self.sessions.running.return_value = True
        self.invoke("gateway", "stop", tty=True, stdin="n\n", status=1)
        self.assertIn("work", self.err)
        self.gateway.stop.assert_not_called()
        self.invoke("gateway", "restart", "--new-token", "--yes")
        self.gateway.restart.assert_called_once_with(new_token=True)
        self.gateway.logs.return_value = "log\n"
        self.assertEqual(self.invoke("gateway", "logs", "-n", "4"), "log\n")
        self.gateway.logs.assert_called_once_with(4)
        self.invoke("gateway", "run")
        self.gateway.run.assert_called_once()

    def test_maintenance_callbacks_and_no_import(self):
        self.invoke("self-install", "here")
        self.update.self_install.assert_called_once_with("here")
        self.invoke("claude", "--from", "client", "--yes")
        source, confirm = self.claude.ensure.call_args.args
        self.assertEqual(source, Path("client"))
        self.assertTrue(confirm("download?"))
        self.update.check.return_value = SimpleNamespace(version="4")
        self.assertIn("4", self.invoke("update", "--check", "--from-dir", "here"))
        self.update.check.assert_called_once_with(Path("here"))
        self.update.apply.side_effect = lambda release, confirm, progress: "Updated" if confirm("update?") else None
        self.assertEqual(self.invoke("update", tty=True, stdin="\n"), "Updated\n")
        self.assertIn("[Y/n]", self.err)
        self.invoke("update", tty=True, stdin="n\n", status=1)
        self.update.rollback.return_value = "Back"
        self.assertEqual(self.invoke("update", "--rollback", "--yes"), "Back\n")
        self.update.uninstall.return_value = None
        self.invoke("uninstall", "--yes")
        self.assertFalse(self.update.uninstall.call_args.args[1]("delete credentials?"))
        self.assertTrue(self.update.uninstall.call_args.kwargs["yes"])
        self.invoke("uninstall", "--keep-credentials")
        self.assertTrue(self.update.uninstall.call_args.args[0])
        self.importer.needed.assert_not_called()
