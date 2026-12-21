import contextlib
import hashlib
import http.server
import json
import os
import signal
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import charmer
from charmer import gateway, util
from charmer.util import CharmerError


def example():
    providers = {
        "a": {"kind": "claude-account", "passthrough": ["wire-a", "fallback"],  # The first one is also a model of its own.
              "key": {"name": "A_KEY", "base_url": "https://a.invalid"}},
        "b": {"kind": "chatgpt-account", "key": {"name": "B_KEY", "base_url": "https://b.invalid/v1"}},
        "c": {"kind": "anthropic", "key_name": "C_KEY", "base_url": "https://c.invalid",
              "key_header": "x-api-key", "strip": ["thinking"]},
        "d": {"kind": "openai", "key_name": "D_KEY", "base_url": "https://d.invalid/v1"},
        "e": {"kind": "openai", "base_url": "http://localhost:9999/v1"},
        "empty": {"kind": "anthropic", "key_name": "A_KEY", "base_url": "https://empty.invalid"},
    }
    models = {}
    for name, provider in providers.items():
        provider["id"] = name
        if name != "empty":
            models[name] = {"key": name, "provider": name, "wire": "wire-" + name,
                            "efforts": ["low", "high"] if name != "e" else []}
    return SimpleNamespace(providers=providers, models=models, codex={"user_agent": "test-agent"},
                           gateway_models={"codex": [], "claude": []})


def selector(cat, key, effort):
    if key == "a":
        return "wire-a[1m]"
    if key in ("b", "c"):
        return f"charmer-{key}-{effort}[1m]"
    return f"charmer-{key}[1m]"


def effort_rule(cat, key, effort):
    if key == "b":
        return "codex", "reasoning.effort", effort
    if key == "c":
        return "claude", "output_config.effort", effort


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        server = self.server
        server.calls.append((self.path, self.headers, gateway.time.monotonic()))
        if self.path == "/healthz":
            return self.reply(server.health, {"status": "ok"})
        if self.path != "/v1/models":
            return self.reply(404, {})
        doc = util.read_json(server.config)
        if server.reject or self.headers.get("Authorization") != "Bearer " + doc["access"]["api-keys"][0]:
            return self.reply(401, {})
        groups = [group for groups in doc["api-keys"].values() for group in groups]
        models = [m for group in groups for m in group["models"]]
        if server.stale:
            models.pop()
        if server.loading:
            server.loading -= 1
        else:
            for aliases in doc["oauth"]["model-alias"].values():
                models.extend(aliases)
        self.reply(200, {"data": [{"id": m["alias"]} for m in models]})

    def reply(self, status, doc):
        self.send_response(status)
        self.end_headers()
        self.wfile.write(json.dumps(doc).encode())


class GatewayTest(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(tempfile.TemporaryDirectory(prefix="gateway test "))
        self.bundle = Path(home) / "bundle"
        self.exe = self.bundle / "libexec/charmer/cli-proxy-api"
        self.enterContext(patch.dict(os.environ, HOME=home, CHARMER_GATEWAY_BIN=str(self.exe)))
        self.server = http.server.HTTPServer(("127.0.0.1", 0), Handler, bind_and_activate=False)
        self.addCleanup(self.server.server_close)
        self.server.server_bind()
        self.server.config = gateway.config_path()
        self.server.calls = []
        self.server.health = 200
        self.server.loading = 0
        self.server.stale = self.server.reject = False
        self.port = self.server.server_port
        self.settings = {"port": self.port, "proxy": None}
        self.cat = example()
        self.keys = {key + "_KEY": "dummy-" + key for key in "ABCD"}
        self.connected = {"a": "account", "b": "account", "c": "key", "d": "key", "e": "keyless", "empty": "key"}
        self.catalog = SimpleNamespace(config=self.config, edit_config=self.edit_config, load=Mock(return_value=self.cat),
                                       alias=lambda s: s.removesuffix("[1m]"), selector=selector, effort_rule=effort_rule)
        self.creds = SimpleNamespace(keys=lambda: self.keys, connected=lambda cat: self.connected,
                                     accounts=Mock(return_value=["test.json"]))
        self.importer = SimpleNamespace(takeover=Mock(return_value=False))
        self.enterContext(patch.multiple(charmer, catalog=self.catalog, creds=self.creds, importer=self.importer, create=True))
        self.enterContext(patch.object(util, "processes", return_value=[]))
        self.mature = gateway._mature
        self.enterContext(patch.object(gateway, "_mature", return_value=True))
        self.clock = 1000
        self.enterContext(patch.object(gateway, "time", SimpleNamespace(time=lambda: self.clock,
                          monotonic=lambda: self.clock, sleep=self.advance)))
        self.popen = self.enterContext(patch.object(subprocess, "Popen", side_effect=self.spawn))
        self.kill = self.enterContext(patch.object(os, "kill"))
        self.argv = [str(self.exe), "--config", str(gateway.config_path()), "--local-model"]
        self.current = (1234, os.getuid(), self.argv)
        self.old = (1235, os.getuid(), [str(self.installed("2.6.1")), "--config",
                                       str(util.config_dir() / "config.yaml"), "--local-model"])
        self.save_settings()

    def installed(self, version):
        return util.install_root() / "versions" / version / "libexec/charmer/cli-proxy-api"

    def advance(self, seconds):
        self.clock += seconds

    def save_settings(self):
        cfg = self.config()
        cfg["settings"] = self.settings
        util.write_json(util.config_dir() / "charmer.json", cfg)

    def config(self):
        return util.read_json(util.config_dir() / "charmer.json", {})

    @contextlib.contextmanager
    def edit_config(self):
        cfg = self.config()
        yield cfg
        cfg.setdefault("server_id", "test-server")
        util.write_json(util.config_dir() / "charmer.json", cfg)

    def listen(self):
        self.server.server_activate()
        thread = threading.Thread(target=self.server.serve_forever, args=(0.01,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)

    def spawn(self, argv, **kwargs):
        self.listen()
        util.processes.return_value = [self.current]
        return SimpleNamespace(poll=lambda: None)

    def render(self):
        return gateway.render(self.cat, self.keys, self.connected,
                              dict(self.settings, server_id="test-server", token="a" * 64))

    def test_account_routes_and_payload(self):
        doc, _ = self.render()
        self.assertEqual(doc["config-version"], 8)
        self.assertEqual(doc["server"]["host"], "127.0.0.1")
        self.assertEqual(doc["server"]["server-id"], "test-server")
        self.assertTrue(doc["server"]["kv-store"]["disabled"])
        self.assertFalse(doc["server"]["response-compression"]["enabled"])
        self.assertEqual(doc["management"]["secret-key"], "")
        self.assertEqual(doc["oauth"]["providers"]["codex"]["header-defaults"]["user-agent"], "test-agent")
        aliases = doc["oauth"]["model-alias"]
        self.assertEqual(aliases["claude"], [{"name": x, "alias": x, "force-mapping": True, "fork": True}
                                            for x in ("wire-a", "fallback")])
        self.assertEqual(aliases["codex"], [{"name": "wire-b", "alias": f"charmer-b-{e}",
                                            "force-mapping": True, "fork": False} for e in ("low", "high")])
        payload = doc["requests"]["payload"]
        self.assertEqual(payload["override"], [
            {"models": [{"name": f"charmer-{key}-{e}", "protocol": protocol}], "params": {param: e}}
            for key, protocol, param in [("b", "codex", "reasoning.effort"), ("c", "claude", "output_config.effort")]
            for e in ("low", "high")])
        self.assertEqual(payload["filter"], [{"models": [{"name": f"charmer-c-{e}", "protocol": "claude"}],
                                              "params": ["thinking"]} for e in ("low", "high")])
        self.assertNotIn("[1m]", json.dumps(doc))
        self.assertFalse(gateway.workdir().exists())
        self.assertFalse(gateway.token_path().exists())

    def test_key_routes_and_extra_header(self):
        self.connected.update(a="key", b="key")
        self.cat.providers["a"]["key_name"] = "D_KEY"
        doc, _ = self.render()
        self.assertEqual(doc["oauth"]["excluded-models"], {"claude": ["*"], "codex": ["*"]})
        self.assertFalse(doc["oauth"]["model-alias"])
        groups = doc["api-keys"]
        a, c = groups["claude"]
        self.assertEqual(a["base-url"], "https://a.invalid")
        self.assertEqual(a["keys"], [{"api-key": "dummy-D"}])
        self.assertEqual([m["alias"] for m in a["models"]], ["wire-a", "fallback"])
        self.assertEqual(c["headers"], {"x-api-key": "dummy-C"})
        self.assertEqual(c["keys"], [{"api-key": "dummy-C"}])
        b, = groups["codex"]
        self.assertEqual(b["disable-image-generation"], "passthrough")
        self.assertEqual(b["request-retry"], 0)
        self.assertEqual(b["keys"], [{"api-key": "dummy-B", "disable-codex-cloaking": True}])
        self.assertEqual([m["thinking"]["levels"] for m in b["models"]], [["low", "high"]] * 2)
        d, e, _ = groups["openai-compatibility"]
        self.assertEqual(d["models"], [{"name": "wire-d", "alias": "charmer-d", "force-mapping": True,
                                        "thinking": {"levels": ["low", "high"]}}])
        self.assertNotIn("thinking", e["models"][0])

    def test_no_empty_groups_or_disconnected_routes(self):
        self.connected = {"empty": "key"}
        doc, _ = self.render()
        self.assertTrue(not doc["api-keys"]["claude"] and not doc["api-keys"]["codex"])
        self.assertEqual(len(doc["api-keys"]["openai-compatibility"]), 1)
        self.assertFalse(doc["oauth"]["model-alias"])
        self.assertEqual(doc["requests"]["payload"], {"override": [], "filter": []})

    def test_no_cloak_on_either_route(self):
        for route in ("account", "key"):
            self.connected.update(a=route, b=route)
            self.assertFalse('"cloak"' in json.dumps(self.render()[0]))

    def test_every_group_has_keys_even_keyless_and_sentinel(self):
        self.connected.update(a="key", b="key")
        groups = self.render()[0]["api-keys"]
        for section in groups.values():
            for group in section:
                self.assertIsInstance(group.get("keys"), list)
                self.assertEqual(bool(group["keys"]), group["name"] not in ("e", "charmer-render"))
                self.assertTrue(group["models"])

    def test_sentinel_last_deterministic_and_tracks_credentials(self):
        doc, sentinel = self.render()
        marker = doc["api-keys"]["openai-compatibility"].pop()
        self.assertEqual(marker, {"name": "charmer-render", "base-url": "http://127.0.0.1:9/v1", "keys": [],
                                 "models": [{"name": "charmer-render", "alias": sentinel, "force-mapping": True}]})
        self.assertEqual(sentinel, "charmer-render-" + hashlib.sha256(util.dump_json(doc).encode()).hexdigest()[:8])
        self.cat.models = dict(reversed(self.cat.models.items()))
        self.connected = dict(reversed(self.connected.items()))
        self.keys = dict(reversed(self.keys.items()))
        self.assertEqual(sentinel, self.render()[1])
        self.keys["C_KEY"] = "replacement"
        self.assertNotEqual(sentinel, self.render()[1])

    def test_catalog_only_for_missing_ids_and_cleanup_on_next_start(self):
        self.assertEqual(gateway.apply(), "not running")
        self.assertEqual(util.read_json(gateway.config_path())["models"]["catalog"], "")
        source = self.bundle / "share/charmer/gateway-models.json"
        original = {s: [{"id": "known"}] for s in ("codex-plus", "codex-team", "codex-pro", "claude", "other")}
        util.write_json(source, original)
        self.cat.gateway_models["claude"].append({"id": "known"})
        gateway.apply()
        self.assertFalse(list(gateway.workdir().glob("models-*.json")))
        self.cat.gateway_models["codex"] = [{"id": "new", "thinking": {"levels": ["low"]}}]
        self.cat.gateway_models["claude"].append({"id": "another"})
        gateway.apply()
        path = Path(util.read_json(gateway.config_path())["models"]["catalog"])
        self.assertEqual(path, gateway.workdir() / f"models-{hashlib.sha256(path.read_bytes()).hexdigest()[:8]}.json")
        registry = util.read_json(path)
        for section in ("codex-plus", "codex-team", "codex-pro"):
            self.assertEqual(registry[section], original[section] + self.cat.gateway_models["codex"])
        self.assertEqual(registry["claude"], [{"id": "known"}, {"id": "another"}])
        self.assertEqual(registry["other"], original["other"])
        self.assertEqual(util.read_json(source), original)
        self.cat.gateway_models["codex"].clear()
        gateway.apply()
        self.assertTrue(path.exists())
        gateway.ensure()
        self.assertFalse(path.exists())
        self.assertTrue(Path(util.read_json(gateway.config_path())["models"]["catalog"]).exists())

    def test_bundle_and_home_paths(self):
        module = self.bundle / "lib/python3.15/site-packages/charmer/gateway.py"
        with patch.object(gateway, "__file__", str(module)), patch.dict(os.environ, CHARMER_GATEWAY_BIN=""):
            self.assertEqual(gateway.binary(), self.exe)
        self.assertEqual(gateway.workdir(), util.home() / ".local/state/charmer/gateway")
        self.assertEqual(gateway.config_path(), util.home() / ".config/charmer/gateway.json")
        self.assertEqual(gateway.token_path(), util.home() / ".config/charmer/api-key")
        self.assertEqual(gateway.base_url(), f"http://127.0.0.1:{self.port}")
        self.settings.clear()
        self.save_settings()
        self.assertEqual(gateway.base_url(), "http://127.0.0.1:18317")

    def test_find_checks_user_binary_exact_config_and_ignores_logins(self):
        pid, uid, argv = self.current
        util.processes.return_value = [(pid, uid + 1, argv), (pid, uid, ["/tmp/cli-proxy-api", *argv[1:]]),
                                      (pid, uid, [argv[0], "--config", argv[2] + ".other"]),
                                      (pid, uid, argv + ["--claude-login"]),
                                      (pid, uid, [" ".join(argv + ["--codex-device-login"])])]
        self.assertIsNone(gateway.find())
        self.assertEqual(gateway.status()["state"], "stopped")
        util.processes.return_value.append(self.current)
        self.assertEqual(gateway.find(), gateway.Gateway(pid, "ours", self.exe))
        installed = self.installed("3.0.1")
        util.processes.return_value = [(pid, uid, [" ".join([str(installed), *argv[1:]])])]
        self.assertEqual(gateway.find(), gateway.Gateway(pid, "ours", installed))
        util.processes.return_value = [self.old]
        self.assertEqual(gateway.find().kind, "charmer2")
        self.assertEqual(gateway.status()["state"], "charmer 2 gateway")

    def test_a_linked_home_folder_still_finds_an_older_version(self):
        real, link = util.home().resolve(), util.home().with_name(util.home().name + "-link")
        link.symlink_to(real)
        self.addCleanup(link.unlink)
        with patch.dict(os.environ, HOME=str(link)):
            exe = real / self.installed("3.0.1").relative_to(link)  # binary() starts it by its real path
            argv = [str(exe), "--config", str(gateway.config_path())]
            util.processes.return_value = [(1234, os.getuid(), argv)]
            self.assertEqual(gateway.find(), gateway.Gateway(1234, "ours", exe))
            self.assertEqual(gateway.status()["version"], "3.0.1")
            old = [str(self.installed("2.6.1")), "--config", str(util.config_dir() / "config.yaml")]
            util.processes.return_value = [(1235, os.getuid(), old)]
            self.assertEqual(gateway.find().kind, "charmer2")

    def test_foreign_port_gets_no_request_or_signal(self):
        gateway.apply()
        self.listen()
        self.assertEqual(gateway.status()["state"], "foreign port")
        self.assertEqual(gateway.served(), set())
        with self.assertRaisesRegex(CharmerError, f"port {self.port} is used by another program"):
            gateway.token()
        gateway.stop()
        self.kill.assert_not_called()
        self.popen.assert_not_called()
        self.assertEqual(self.server.calls, [])

    def test_takeover_interactive_and_helper_decline(self):
        util.processes.return_value = [self.old]
        with self.assertRaisesRegex(CharmerError, "older sessions"):
            gateway.token()
        self.importer.takeover.assert_called_once_with(False, yes=False)
        self.popen.assert_not_called()
        self.importer.takeover.return_value = True
        gateway.ensure(interactive=True)
        self.importer.takeover.assert_called_with(True, yes=False)
        self.kill.assert_not_called()
        self.popen.assert_called_once()

    def test_yes_answers_takeover_for_start_stop_and_restart(self):
        def takeover(interactive, yes):
            util.processes.return_value = []
            return yes

        self.importer.takeover.side_effect = takeover
        self.enterContext(patch.object(gateway.sys.stdin, "isatty", return_value=False))
        with patch.object(gateway, "_start") as start:
            for action in (gateway.ensure, gateway.stop, gateway.restart):
                util.processes.return_value = [self.old]
                self.importer.takeover.reset_mock()
                action(yes=True)
                self.importer.takeover.assert_called_once_with(False, yes=True)
        self.assertEqual(start.call_count, 2)
        self.kill.assert_not_called()

    def test_detached_start_local_registry_readiness_and_log_rotation(self):
        log = util.private_dir(gateway.workdir()) / "gateway.log"
        with log.open("wb") as f:
            f.truncate((8 << 20) + 1)
        self.server.loading = 2
        gateway.ensure()
        args, kwargs = self.popen.call_args
        self.assertEqual(args, (self.argv,))
        self.assertTrue(kwargs["start_new_session"])
        self.assertEqual(kwargs["cwd"], gateway.workdir())
        self.assertEqual(kwargs["env"], gateway.child_env())
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        self.assertIs(kwargs["stdout"], kwargs["stderr"])
        self.assertEqual(kwargs["stdout"].name, str(log))
        self.assertTrue(log.with_name("gateway.log.1").exists())
        for p in (log, gateway.config_path(), gateway.token_path()):
            self.assertEqual(p.stat().st_mode & 0o777, 0o600)
        self.assertEqual(len([p for p, _, _ in self.server.calls if p == "/v1/models"]), 3)
        self.assertEqual(self.server.calls[0][0], "/healthz")
        for path, headers, when in self.server.calls:
            if path == "/healthz":
                self.assertNotIn("Authorization", headers)
            else:
                self.assertGreaterEqual(when - 1000, 1)
                self.assertNotIn("anthropic-version", headers)
                self.assertNotIn("claude", headers.get("User-Agent", "").lower())
        self.assertIn("charmer-b-high", gateway.served())

    def test_existing_process_age_and_bind_loser_disappearing(self):
        proc = gateway.Gateway(self.current[0], "ours", self.exe)
        fields = "1234 (test command) S " + "0 " * 18 + "1000 0 0"
        self.enterContext(patch.object(gateway.sys, "platform", "linux"))
        self.enterContext(patch.object(Path, "read_text", return_value=fields))
        self.enterContext(patch.object(os, "sysconf", return_value=100))
        gateway.time.CLOCK_BOOTTIME = 1
        gateway.time.clock_gettime = Mock(return_value=10.1)
        self.assertFalse(self.mature(proc))
        self.assertEqual(self.clock, 1001)
        gateway.time.clock_gettime.return_value = 11
        self.assertTrue(self.mature(proc))
        self.assertEqual(self.clock, 1001)
        with patch.object(gateway.sys, "platform", "darwin"), patch.object(subprocess, "run") as ps:
            ps.return_value.stdout = b" 00:00\n"
            self.assertFalse(self.mature(proc))
            ps.return_value.stdout = b" 00:05\n"
            self.assertTrue(self.mature(proc))

    def test_unproven_gateway_never_gets_token(self):
        gateway.ensure()
        self.server.calls.clear()
        gateway._mature.return_value = False
        self.assertFalse(gateway.served())
        with self.assertRaises(CharmerError):
            gateway.token()
        self.assertFalse(self.server.calls)
        gateway._mature.return_value = True
        self.server.health = 503
        self.assertFalse(gateway.served())
        with self.assertRaises(CharmerError):
            gateway.token()
        self.assertTrue(all(path == "/healthz" and not headers.get("Authorization")
                            for path, headers, _ in self.server.calls))

    def test_helper_reuses_healthy_gateway_without_catalog_and_checks_url(self):
        gateway.ensure()
        self.server.calls.clear()
        self.catalog.load.reset_mock()
        util.processes.reset_mock()
        with patch.dict(os.environ, ANTHROPIC_BASE_URL=gateway.base_url()):
            self.assertTrue(gateway.token() == gateway.token_path().read_text().strip())
        self.assertEqual([p for p, _, _ in self.server.calls], ["/healthz"])
        util.processes.assert_called_once()
        for address in ("", "http://localhost:1234", gateway.base_url() + "/"):
            with patch.dict(os.environ, ANTHROPIC_BASE_URL=address), self.assertRaisesRegex(CharmerError, "different"):
                gateway.token()
        self.catalog.load.assert_not_called()
        self.popen.assert_called_once()

    def test_invalid_token_is_not_returned_or_echoed(self):
        gateway.ensure()
        util.write_private(gateway.token_path(), b"bad-token\xff")
        with self.assertRaisesRegex(CharmerError, "missing or invalid") as caught:
            gateway.token()
        self.assertNotIn("bad-token", str(caught.exception))
        self.assertIn("--new-token", caught.exception.fix)

    def test_automatic_start_limit_expires_and_explicit_start_resets_it(self):
        self.popen.side_effect = None
        self.popen.return_value.poll.return_value = 1
        for _ in range(3):
            with self.assertRaisesRegex(CharmerError, "exited"):
                gateway.token()
        with self.assertRaisesRegex(CharmerError, "3 times"):
            gateway.token()
        self.assertEqual(self.popen.call_count, 3)
        self.advance(601)
        with self.assertRaisesRegex(CharmerError, "exited"):
            gateway.token()
        self.popen.side_effect = self.spawn
        gateway.ensure()
        self.assertEqual(util.read_json(gateway.workdir() / "starts.json"), [])

    def test_child_exit_bind_error_and_concurrent_start(self):
        def fail(argv, **kwargs):
            kwargs["stderr"].write(b"bind: address already in use\n")
            return SimpleNamespace(poll=lambda: 1)
        self.popen.side_effect = fail
        with self.assertRaisesRegex(CharmerError, f"port {self.port}"):
            gateway.ensure()

        def race(argv, **kwargs):
            self.spawn(argv, **kwargs)
            return fail(argv, **kwargs)
        self.popen.side_effect = race
        gateway.ensure()
        self.assertEqual([p for p, _, _ in self.server.calls], ["/healthz"])

    def test_wait_for_sentinel_even_when_accounts_absent(self):
        self.creds.accounts.return_value = []
        self.server.stale = True
        self.enterContext(patch.object(gateway.time, "sleep", side_effect=lambda _: self.advance(5)))
        with self.assertRaisesRegex(CharmerError, "45 seconds"):
            gateway.ensure()
        self.assertTrue(any(p == "/v1/models" for p, _, _ in self.server.calls))

    def test_apply_no_rewrite_changed_proxy_and_reload_failure(self):
        gateway.ensure()
        old = gateway.config_path().stat().st_ino
        self.assertEqual(gateway.apply(), "applied")
        self.assertEqual(old, gateway.config_path().stat().st_ino)
        self.settings["proxy"] = "http://localhost:7777"
        self.save_settings()
        self.assertEqual(gateway.apply(), "applied")
        self.assertNotEqual(old, gateway.config_path().stat().st_ino)
        doc = util.read_json(gateway.config_path())
        self.assertEqual(doc["requests"]["proxy-url"], self.settings["proxy"])
        self.assertEqual(doc["server"]["server-id"], self.config()["server_id"])
        self.server.stale = True
        self.keys["C_KEY"] = "changed"
        start = self.clock
        with self.assertRaisesRegex(CharmerError, "did not take") as caught:
            gateway.apply()
        self.assertIn("charmer gateway restart", caught.exception.fix)
        self.assertAlmostEqual(self.clock - start, 5, delta=0.11)

    def test_port_change_requires_restart_before_any_authenticated_request(self):
        gateway.ensure()
        self.settings["port"] = self.port - 1
        self.save_settings()
        self.server.calls.clear()
        with self.assertRaisesRegex(CharmerError, "port changed"):
            gateway.apply()
        with self.assertRaises(CharmerError):
            gateway.token()
        self.assertFalse(gateway.served())
        self.assertTrue(gateway.status()["restart_pending"])
        self.assertFalse(self.server.calls)

    def test_status_counts_models_and_reports_pending_restart(self):
        util.write_json(self.bundle / "MANIFEST.json", {"gateway": {"version": "8.1.31"}})
        gateway.ensure()
        result = gateway.status()
        self.assertEqual(result, {"state": "running", "pid": self.current[0], "endpoint": gateway.base_url(),
                                  "version": "8.1.31", "served": 8, "restart_pending": None})
        self.server.reject = True
        self.assertIn("401", gateway.status()["restart_pending"])
        self.server.reject = False
        self.server.stale = True
        self.assertIn("configuration", gateway.status()["restart_pending"])
        self.server.stale = False
        gateway.config_path().unlink()
        with patch.object(gateway, "served", return_value={"m"}):
            self.assertIn("configuration", gateway.status()["restart_pending"])
        self.argv[0] = str(self.installed("3.0.0"))
        self.assertIn("installed", gateway.status()["restart_pending"])

    def test_restart_stops_only_our_gateway_then_rotates_on_request(self):
        gateway.apply()
        first = gateway.token_path().read_bytes()
        util.processes.return_value = [self.current]
        self.kill.side_effect = lambda pid, sig: setattr(util.processes, "return_value", [])
        gateway.restart(new_token=True)
        self.kill.assert_called_once_with(self.current[0], signal.SIGTERM)
        self.assertTrue(gateway.token_path().read_bytes() != first)
        self.assertTrue(gateway.served())
        with patch.object(gateway, "stop"), patch.object(gateway, "ensure") as ensure:
            before = gateway.token_path().read_bytes()
            gateway.restart(yes=True)
            self.assertTrue(gateway.token_path().read_bytes() == before)
            ensure.assert_called_once_with(yes=True)

    def test_stop_has_a_deadline(self):
        util.processes.return_value = [self.current]
        proc = gateway.find()
        with patch.object(gateway, "terminate", wraps=gateway.terminate) as terminate:
            with self.assertRaisesRegex(CharmerError, "30 seconds"):
                gateway.stop()
            terminate.assert_called_once_with(proc)
        self.kill.assert_called_once_with(proc.pid, signal.SIGTERM)
        self.assertAlmostEqual(self.clock - 1000, 30, delta=0.11)

    def test_login_and_foreground_argv_and_clean_environment(self):
        env = {"LANG": "C", "LC_TIME": "C", "TMPDIR": "/tmp", "SSL_CERT_FILE": "cert", "SSL_CERT_DIR": "trust"}
        with patch.dict(os.environ, **env, HOME=str(util.home()), CHARMER_GATEWAY_BIN=str(self.exe),
                        SECRET_API_KEY="fake", DISPLAY=":0", MANAGEMENT_PASSWORD="bad", HTTPS_PROXY="proxy", clear=True):
            self.assertEqual(gateway.child_env(), dict(env, HOME=str(util.home()), PATH="/usr/bin:/bin", TZ="UTC"))
            self.assertEqual(gateway.login_argv("codex"), self.argv + ["--codex-device-login"])
            self.assertEqual(gateway.login_argv("claude", True), self.argv + ["--claude-login", "--no-browser"])
            self.assertEqual(gateway.login_argv("claude"), self.argv + ["--claude-login"])
            with patch.dict(os.environ, SSH_TTY="ssh"):
                self.assertEqual(gateway.login_argv("claude")[-1], "--no-browser")
            with patch.object(os, "execve") as execute, patch.object(os, "chdir") as chdir:
                gateway.run()
                self.assertTrue(gateway.config_path().exists())
                chdir.assert_called_once_with(gateway.workdir())
                execute.assert_called_once_with(str(self.exe), self.argv, gateway.child_env())

    def test_login_rejects_dotenv_before_creating_auth_folder(self):
        folder = util.private_dir(util.state_dir() / "gateway\x1b")
        (folder / ".env").touch()
        with patch.object(gateway, "workdir", return_value=folder), self.assertRaisesRegex(CharmerError, r"\.env") as error:
            gateway.login_argv("codex")
        self.assertNotIn("\x1b", error.exception.fix)
        self.assertFalse((util.data_dir() / "auth").exists())
        gateway.login_argv("codex")
        self.assertTrue(gateway.workdir().is_dir())
        self.assertTrue((util.data_dir() / "auth").is_dir())

    def test_dotenv_and_windows_drive_block_start(self):
        (util.private_dir(gateway.workdir()) / ".env").touch()
        for call in (gateway.run, gateway.ensure, lambda: gateway.login_argv("claude")):
            with self.assertRaisesRegex(CharmerError, r"\.env"):
                call()
        mount = str(util.home().resolve()).replace(" ", r"\040")
        with patch.object(gateway, "_wsl", return_value=True), patch.object(Path, "read_text", return_value=f"C: {mount} 9p rw 0 0"):
            with self.assertRaisesRegex(CharmerError, "Windows drive"):
                gateway.login_argv("codex")
        self.popen.assert_not_called()

    def test_logs_and_exit_cause_never_print_credentials_or_controls(self):
        self.assertEqual(gateway.logs(3), "")
        gateway.apply()
        log = gateway.workdir() / "gateway.log"
        secrets = ["bearer_value", "header_value", "sk-short", "A/2+" * 12, "f" * 64, self.keys["D_KEY"]]
        util.write_private(log, f'old\nBearer {secrets[0]} "X-API-Key": "{secrets[1]}"\n'
                           + " ".join(secrets[2:]) + "\x1b[0m failed\n")
        self.popen.side_effect = None
        self.popen.return_value.poll.return_value = 1
        with self.assertRaises(CharmerError) as caught:
            gateway.ensure()
        self.assertNotIn("old", gateway.logs(2))
        for text in (gateway.logs(2), str(caught.exception)):
            self.assertIn("failed", text)
            self.assertFalse(any(value in text for value in secrets + ["\x1b"]))
