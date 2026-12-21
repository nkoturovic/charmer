import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from charmer import __version__, catalog, cli, creds, discover, gateway, importer, net, update, util
from charmer.discover import Found

FIXTURES = Path(__file__).parent / "fixtures/listings"
SERIES = __version__.rsplit(".", 1)[0]
CATALOG = "https://raw.githubusercontent.com/nkoturovic/charmer/catalog/catalog.json"
REGISTRY = "https://raw.githubusercontent.com/router-for-me/models/refs/heads/main/models.json"
LOCAL = {"kind": "openai", "name": "Local", "base_url": "http://box.lan/v1", "family": "local"}
APPLY = gateway.apply


class DiscoverTest(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"HOME": home}))
        self.cat = catalog.load()
        self.keys = {}
        self.enterContext(patch.object(creds, "keys", return_value=self.keys))
        self.apply = self.enterContext(patch.object(gateway, "apply"))
        self.enterContext(patch.object(gateway, "binary", return_value=util.home() / "libexec/charmer/proxy"))
        util.write_json(util.install_root() / "current/MANIFEST.json", {"version": "3.0.0", "target": "test"})
        self.check = self.enterContext(patch.object(update, "check", wraps=update.check))
        self.get = self.enterContext(patch.object(net, "get", side_effect=self.fetch))
        self.responses = {}
        self.cache = util.state_dir() / "refresh.json"
        self.release = "3.0.0"

    def fetch(self, url, limit=1 << 20, timeout=20, headers=None, hosts=()):
        if url == "https://github.com/nkoturovic/charmer/releases/latest/download/MANIFEST.json":
            self.assertEqual((hosts, headers), (net.GITHUB, None))
            return json.dumps({"name": "charmer", "format": 1, "version": self.release}).encode()
        self.assertEqual((limit, timeout, hosts), (4 << 20, 20, ()))
        if url in (REGISTRY, CATALOG, CATALOG + ".sshsig"):
            self.assertFalse(headers)
        if url not in self.responses:
            raise util.CharmerError("offline")
        data = self.responses[url]
        if isinstance(data, Exception):
            raise data
        return data if isinstance(data, bytes) else json.dumps(data).encode()

    def connect(self, provider, fixture):
        doc = self.cat.providers[provider]
        self.keys[doc["key_name"]] = provider + "-secret"
        url = doc["listing"]["url"]
        self.responses[url] = util.read_json(FIXTURES / (fixture + ".json"))
        return url

    def test_provider_shapes_and_headers(self):
        for provider, fixture, expected, headers in (
            ("kimi", "anthropic", Found("kimi", "claude-test", "Claude Test", 300000, ["low", "high"]),
             {"x-api-key": "kimi-secret", "anthropic-version": "2023-06-01"}),
            ("meta", "openai", Found("meta", "chat-test", "chat-test"), {"Authorization": "Bearer meta-secret"}),
            ("openrouter", "openrouter", Found("openrouter", "~openai/gpt-sol-latest", "OpenAI: GPT Sol",
                                              1000000, ["high", "xhigh"], "openai/gpt-6.2-sol"), {}),
            ("deepseek", "deepseek", Found("deepseek", "deepseek-flash", "deepseek-flash"),
             {"Authorization": "Bearer deepseek-secret"}),
            ("mistral", "mistral", Found("mistral", "mistral-5-0-flash", "Mistral 5 Flash", 1000000),
             {"Authorization": "Bearer mistral-secret"}),
        ):
            with self.subTest(provider=provider):
                url = self.connect(provider, fixture)
                self.assertEqual(discover.listing(provider, self.cat)[0], expected)
                self.get.assert_called_with(url, limit=4 << 20, headers=headers)
        self.get.reset_mock()
        self.assertEqual(discover.listing("qwen", self.cat), [])
        self.get.assert_not_called()

    def test_user_endpoint_top_level_rows_and_field_order(self):
        with catalog.edit_config() as doc:
            doc["providers"]["box"] = LOCAL
        self.responses["http://box.lan/v1/models"] = [
            None, {}, {"id": "bad\n"}, {"id": "Long:Model", "display_name": "A\x1b\nB", "name": "C",
             "context_window": 75000, "max_input_tokens": 500000, "effort": {"supported_levels": ["low"]},
             "thinking": {"levels": ["high"]}}, {"id": "small", "think_efforts": {"valid_efforts": ["max"]}}]
        self.assertEqual(discover.listing("box", catalog.load()),
                         [Found("box", "Long:Model", "A B", 75000, ["low"]), Found("box", "small", "small", None, ["max"])])
        self.assertFalse(self.get.call_args.kwargs["headers"])
        with catalog.edit_config() as doc:
            doc["providers"]["hub"] = {"kind": "anthropic", "name": "Hub", "base_url": "https://hub.example",
                                       "key_name": "HUB_KEY"}
        self.keys["HUB_KEY"] = "hub-secret"
        self.responses["https://hub.example/v1/models"] = {"data": [{"id": "hub-model"}]}
        self.assertEqual(discover.listing("hub", catalog.load()), [Found("hub", "hub-model", "hub-model")])
        self.assertEqual(self.get.call_args.kwargs["headers"], {"Authorization": "Bearer hub-secret"})

    def test_progress_precedes_each_listing(self):
        self.connect("mistral", "mistral")
        self.connect("kimi", "anthropic")
        events = []

        def listing(provider, cat, registry):
            events.append(provider)
            return []

        with patch.object(discover, "listing", side_effect=listing):
            discover.refresh(progress=lambda *args: events.append(args))
        self.assertEqual(events, [("kimi", 1, 2), "kimi", ("mistral", 2, 2), "mistral"])

    def test_new_persists_without_duplicates_or_existing_wires(self):
        url = self.connect("mistral", "mistral")
        self.assertEqual(discover.refresh()["new"], [])
        self.responses[url] = [{"id": "mistral-5-flash"}, {"id": "fresh", "name": "Fresh", "context_length": 90000,
                               "reasoning": {"supported_efforts": ["low", "medium", "max"]}}, {"id": "fresh"}]
        state = discover.refresh(force=True)
        self.assertEqual(util.read_json(self.cache), state)
        self.assertEqual(state["new"][0]["found"], state["at"])
        self.assertEqual(discover.news(), [Found("mistral", "fresh", "Fresh", 90000, ["low", "medium", "max"], found=state["at"])])
        # charmer 3.1.1 reads these rows after a rollback and accepts no other field.
        self.assertEqual(set(state["new"][0]), {"provider", "id", "name", "context", "efforts", "target", "found"})
        self.responses[url].append({"id": "mistral-5-0-flash"})
        self.assertEqual(discover.refresh(force=True)["new"], state["new"])
        self.responses[url] = []
        self.assertEqual(discover.refresh(force=True)["new"], state["new"])
        self.apply.assert_not_called()

    def test_a_model_is_new_for_a_month_and_announced_until_viewed(self):
        url = self.connect("mistral", "mistral")
        discover.refresh()
        self.responses[url] = [{"id": "fresh"}, {"id": "older"}]
        state = discover.refresh(force=True)
        self.assertEqual([m.id for m in discover.unseen({"mistral"})], ["fresh", "older"])
        self.assertEqual(discover.unseen({"meta"}), [])
        discover.mark_viewed("")
        self.assertEqual(discover.saved(), state)
        discover.mark_viewed(state["at"])
        self.assertEqual((discover.unseen({"mistral"}), len(discover.news())), ([], 2))
        with patch.object(util, "now", return_value="2999-12-31T00:00:00Z"):
            self.responses[url].append({"id": "next"})
            state = discover.refresh(force=True)
        self.assertEqual([m.id for m in discover.unseen({"mistral"})], ["next"])
        self.assertEqual([row["id"] for row in state["new"]], ["next"])  # a month on, the others are no news
        self.assertIn("fresh", state["seen"]["mistral"])

    def test_a_model_is_new_for_thirty_days_to_the_second_with_or_without_a_refresh(self):
        url = self.connect("mistral", "mistral")
        with patch.object(util, "now", return_value="2026-12-21T10:00:00Z") as now:
            discover.refresh()
            self.responses[url] = [{"id": "fresh"}]
            discover.refresh(force=True)
            saved = self.cache.read_text()
            for at, count in (("2027-01-20T09:59:59Z", 1), ("2027-01-20T10:00:00Z", 0)):
                with self.subTest(at=at):
                    now.return_value = at
                    util.write_private(self.cache, saved)
                    self.assertEqual((len(discover.news()), len(discover.unseen({"mistral"}))), (count, count))
                    self.assertEqual(self.cache.read_text(), saved)
                    self.assertEqual(len(discover.refresh(force=True)["new"]), count)

    def test_new_is_removed_only_for_matching_provider_and_wire(self):
        urls = [self.connect("mistral", "mistral"), self.connect("meta", "openai")]
        discover.refresh()
        for url in urls:
            self.responses[url] = [{"id": "fresh"}]
        state = discover.refresh(force=True)
        self.assertEqual(len(state["new"]), 2)
        discover.add("mistral", "fresh")
        self.responses.clear()
        remaining = discover.refresh(force=True)["new"]
        self.assertEqual(remaining, [row for row in state["new"] if row["provider"] == "meta"])

    def test_refresh_stores_http_codes_not_error_text(self):
        for provider, fixture, status in (("mistral", "mistral", 401), ("kimi", "anthropic", 403),
                                          ("meta", "openai", 404), ("deepseek", "deepseek", None)):
            error = util.CharmerError("do not save this")
            error.status = status
            self.responses[self.connect(provider, fixture)] = error
        discover.refresh()
        self.assertEqual(util.read_json(self.cache)["errors"], {
            "mistral": "401", "kimi": "403", "meta": "404", "deepseek": "unreachable",
            "catalog": "catalog update: offline"})
        unpublished = util.CharmerError("the server returned HTTP 404")
        unpublished.status = 404
        self.responses[CATALOG] = unpublished
        self.assertNotIn("catalog", discover.refresh(force=True)["errors"])

    def test_error_does_not_seed_or_echo_the_key(self):
        url = self.connect("mistral", "mistral")
        self.connect("meta", "openai")
        self.responses[url] = [{"id": "mistral-secret"}]
        state = discover.refresh()
        self.assertIn("mistral", state["errors"])
        self.assertNotIn("mistral-secret", self.cache.read_text())
        self.assertEqual(state["seen"], {"meta": ["chat-test"]})
        self.responses[url] = [{"id": "added"}]
        self.assertEqual(discover.refresh(force=True)["new"], [])

    def test_alias_retarget(self):
        url = self.connect("openrouter", "openrouter")
        self.assertEqual(discover.refresh()["targets"], {"or-gpt": "openai/gpt-6.2-sol"})
        self.responses[url]["data"][0]["alias_target"]["slug"] = "openai/gpt-next"
        self.assertEqual(discover.refresh(force=True)["moved"], {"or-gpt": ["openai/gpt-6.2-sol", "openai/gpt-next"]})
        self.assertEqual(discover.refresh(force=True)["moved"], {})

    def test_daily_background_and_manual_refresh(self):
        self.release = f"{SERIES}.10"
        with patch.object(subprocess, "Popen") as launch:
            discover.refresh_in_background()
            discover.refresh_in_background()
            launch.assert_called_once_with([util.launcher(), "refresh", "--background"], start_new_session=True,
                                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            state = discover.refresh()
            self.assertEqual(discover.release_available(), f"{SERIES}.10")
            self.assertEqual(discover.refresh(), state)
            discover.refresh_in_background()
            launch.assert_called_once()
            self.check.assert_called_once_with()
            util.write_json(self.cache, dict(state, at="2000-01-01T00:00:00Z", scheduled="2000-01-01"))
            discover.refresh_in_background()
            self.assertEqual(launch.call_count, 2)
        with catalog.edit_config() as doc:
            doc["settings"]["auto_refresh"] = False
        util.write_json(self.cache, {})
        with patch.object(subprocess, "Popen") as launch:
            discover.refresh_in_background()
            launch.assert_not_called()
        self.assertEqual(discover.refresh(), {})
        self.release = "2.6.1"
        discover.refresh(force=True)
        self.assertIsNone(discover.release_available())
        self.assertEqual(self.check.call_count, 2)

    def test_a_shown_move_is_cleared_unless_a_refresh_replaced_it(self):
        newer = {"moved": {"astra": ["two", "three"]}, "current": {"astra": "three"}}
        util.write_json(self.cache, newer)
        discover.clear_moved({"astra": ["one", "two"]})
        self.assertEqual(discover.saved(), newer)
        discover.clear_moved(newer["moved"])
        self.assertEqual(discover.saved(), {"current": {"astra": "three"}})

    def test_derive_and_override(self):
        key, model = discover.derive("deepseek", Found("deepseek", "Sol"), self.cat)
        self.assertEqual((key, model["context"], model["default_effort"]), ("deepseek-sol", 1000000, "high"))
        key, model = discover.derive("openrouter", Found("openrouter", "moonshotai/new"), self.cat)
        self.assertEqual((key, model["context"], model["family"]), ("moonshotai-new", 770000, "moonshot"))
        _, model = discover.derive("mistral", Found("mistral", "unsorted", efforts=["max", "low", "medium", "max"]), self.cat)
        self.assertEqual((model["efforts"], model["default_effort"]), (["low", "medium", "max"], "medium"))
        with catalog.edit_config() as doc:
            doc["providers"]["box"] = LOCAL
        key = discover.add("box", "7B:Chat")
        model = catalog.load().models[key]
        self.assertEqual((key, model["context"], model["efforts"], model["lead"]), ("box-7b-chat", 200000, [], True))
        discover.add("box", "other", key="mine", name="Tiny", context=50000, efforts=["medium"], default_effort="medium")
        model = catalog.load().models["mine"]
        self.assertEqual((model["name"], model["lead"], model["default_effort"]), ("Tiny", False, "medium"))
        key = discover.add("box", "Edge", Found("box", "Edge", "Edge 64k", 64000, ["low"]))
        model = catalog.load().models[key]
        self.assertEqual((model["name"], model["context"], model["efforts"], model["lead"]), ("Edge 64k", 64000, ["low"], False))
        for kwargs in ({"key": "sol"}, {"key": "sol-high"}, {"context": 0},
                       {"efforts": ["low"], "default_effort": "high"}):
            with self.assertRaises(util.CharmerError):
                discover.add("box", "bad", **kwargs)
        self.assertEqual(self.apply.call_count, 3)

    def test_add_from_news(self):
        url = self.connect("deepseek", "deepseek")
        discover.refresh()
        self.responses[url] = [{"id": "new", "name": "Fresh", "context_window": 100000,
                               "effort": {"supported_levels": ["low", "medium", "max"]}}]
        discover.refresh(force=True)
        self.assertEqual(discover.add("deepseek", "new"), "new")
        model = catalog.load().models["new"]
        self.assertEqual((model["name"], model["context"], model["lead"], model["default_effort"]),
                         ("Fresh", 100000, True, "medium"))
        self.assertEqual(discover.news(), [])
        self.apply.assert_called_once_with()

    def test_registry_failure_is_not_retried_for_the_other_account(self):
        self.enterContext(patch.object(creds, "accounts", return_value=["account"]))
        self.connect("deepseek", "deepseek")
        error = util.CharmerError("the server returned HTTP 403")
        error.status = 403
        self.responses[REGISTRY] = error
        state = discover.refresh()
        self.assertEqual(state["errors"]["anthropic"], "403")
        self.assertEqual(state["errors"]["openai"], "403")
        self.assertEqual(set(state["seen"]), {"deepseek"})
        self.assertEqual(sum(call.args[0] == REGISTRY for call in self.get.call_args_list), 1)
        with self.assertRaises(util.CharmerError):
            discover.add("openai", "unlisted")
        self.apply.assert_not_called()

    def test_one_public_registry_for_both_accounts_and_copy_only_missing_entry(self):
        data = self.responses[REGISTRY] = util.read_json(FIXTURES / "models.json")
        self.enterContext(patch.object(creds, "accounts", return_value=["account"]))
        self.assertEqual(discover.listing("anthropic", self.cat),
                         [Found("anthropic", "claude-test", "Claude Test", 500000, ["low", "high"])])
        self.get.reset_mock()
        self.assertEqual(discover.refresh()["seen"], {"anthropic": ["claude-test"], "openai": ["gpt-test"]})
        self.assertEqual(sum(call.args[0] == REGISTRY for call in self.get.call_args_list), 1)
        util.write_json(util.home() / "share/charmer/gateway-models.json", data | {"codex-pro": []})
        discover.add("anthropic", "claude-test")
        discover.add("openai", "gpt-test")
        self.assertEqual(catalog.config()["gateway_models"], {"codex": data["codex-pro"]})
        self.assertEqual(catalog.load().models["gpt-test"]["context"], 400000)
        self.assertEqual(self.apply.call_count, 2)
        del self.responses[REGISTRY]
        self.assertEqual(discover.refresh(force=True)["registry"]["claude"], data["claude"])

    def signer(self):
        """A function that publishes a catalog update, signed with a key this charmer trusts unless told otherwise."""
        good, bad, signers = (util.home() / name for name in ("good", "bad", "allowed_signers"))
        for path in (good, bad):
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", path], check=True)
        signers.write_text("release@charmer " + good.with_suffix(".pub").read_text())
        self.enterContext(patch.object(update, "SIGNERS", signers))

        def publish(serial, versions=(SERIES,), key=good, namespace="charmer-catalog", name="sol"):
            data = {"serial": serial, "for": versions, "codex": {"version": str(serial)},
                    "models": {name: dict(self.cat.models["sol"], wire="gpt-next")}}
            raw = self.responses[CATALOG] = json.dumps(data).encode()
            signed = subprocess.run(["ssh-keygen", "-Y", "sign", "-n", namespace, "-f", key],
                                    input=raw, capture_output=True, check=True)
            self.responses[CATALOG + ".sshsig"] = signed.stdout

        return publish, bad

    def test_a_catalog_update_and_a_configuration_change_cannot_clash_unseen(self):
        publish, _ = self.signer()
        with catalog.edit_config():
            pass
        mine = {"provider": "mistral", "wire": "own", "name": "Mine", "context": 200000}
        edits = []

        def edit(*args):
            """Another command adds a model whose name the update uses too, once the update was found to fit."""
            if args[0] == catalog.update_path().with_suffix(".json.sshsig") and not edits:
                edits.append(True)
                with self.assertRaisesRegex(util.CharmerError, "held by another"), catalog.edit_config() as doc:
                    doc["models"]["mine"] = mine
            write(*args)

        write, lock = util.write_private, util.lock
        publish(3, name="mine")
        with patch.object(util, "write_private", edit), patch.object(util, "lock", lambda p, wait=10: lock(p, 0)):
            self.assertEqual(discover.refresh(force=True)["catalog_serial"], 3)
        self.assertTrue(edits)
        self.assertEqual(catalog.load().serial, 3)
        with self.assertRaisesRegex(util.CharmerError, "mine is already in use"), catalog.edit_config() as doc:
            doc["models"]["mine"] = mine

        def apply():
            with catalog.edit_config():  # Applying can need the lock too, so it must be free again by then.
                pass

        self.apply.side_effect = apply
        publish(4)
        with patch.object(util, "lock", lambda p, wait=10: lock(p, 0)):
            self.assertEqual(discover.refresh(force=True)["errors"].get("catalog"), None)

    def test_a_background_refresh_leaves_the_import_to_do(self):
        publish, _ = self.signer()
        publish(3)
        self.apply.side_effect = APPLY
        util.write_json(util.config_dir() / "choices.json", {"window_ceiling": 400000})
        self.assertEqual(cli.main(["refresh", "--background"]), 0)
        self.assertEqual((catalog.load().serial, discover.saved()["errors"]), (3, {}))
        self.assertTrue(importer.needed())
        self.assertEqual([p.name for p in util.config_dir().glob("*") if p.suffix != ".lock"], ["choices.json"])
        with patch("sys.stderr"):
            importer.run()
        self.assertEqual(catalog.config()["settings"]["window_ceiling"], 400000)

    def test_account_models_come_from_the_list_that_was_shown(self):
        self.enterContext(patch.object(creds, "accounts", return_value=["account"]))
        util.write_json(util.home() / "share/charmer/gateway-models.json", {"claude": [None, {}, {"id": "claude-pinned"}]})
        fresh = [None, {}, {"id": 5}, {"id": "claude-fresh", "context_length": 300000}]
        self.responses[REGISTRY] = {"claude": fresh, "codex-pro": [{"id": "gpt-fresh"}]}
        # A saved list can lack an account, when the public one had no usable entry for it.
        for provider, wire, partial in (("anthropic", "claude-fresh", {"codex-pro": []}), ("openai", "gpt-fresh", {"claude": []})):
            with self.subTest(provider=provider):
                registry = dict(partial)
                self.assertEqual([m.id for m in discover.listing(provider, self.cat, registry)], [wire])
                with self.assertRaisesRegex(util.CharmerError, "not in the account model list"):
                    discover.add(provider, wire)  # Nothing was saved, so only the list that was shown has it.
                self.assertEqual(discover.add(provider, wire, registry=registry), wire)
        self.assertEqual(catalog.config()["gateway_models"], {"claude": fresh[-1:], "codex": [{"id": "gpt-fresh"}]})
        self.assertEqual(discover.add("anthropic", "claude-pinned"), "claude-pinned")
        util.write_json(self.cache, {"registry": {"claude": [None, {}, {"id": "claude-saved"}]}})
        self.assertEqual(discover.add("anthropic", "claude-saved", registry=registry), "claude-saved")

    def test_signed_catalog(self):
        sign, bad = self.signer()
        with catalog.edit_config():
            pass  # Before the import, an update is not applied.

        def publish(*args, **kwargs):
            sign(*args, **kwargs)
            return discover.refresh(force=True)["catalog_serial"]

        self.assertEqual(publish(1, [SERIES]), 1)
        self.assertFalse(catalog.update_path().exists())
        self.assertIsNone(discover.check_stored())
        self.apply.assert_not_called()
        path = catalog.update_path()
        with patch.object(util, "write_private", wraps=util.write_private) as write:
            self.assertEqual(publish(3, [SERIES]), 3)
        self.assertEqual([c.args[0] for c in write.call_args_list[:2]], [path.with_suffix(".json.sshsig"), path])
        self.apply.assert_called_once_with()
        self.assertEqual(util.read_json(self.cache)["moved"], {"sol": ["gpt-6.2-sol", "gpt-next"]})
        self.assertEqual(catalog.load().codex["version"], "3")
        for args in ((4, [SERIES], bad), (4, [SERIES], util.home() / "good", "charmer-release"), (2, [SERIES]),
                     (4, ["4.0"]), (4, SERIES)):
            self.assertEqual(publish(*args), 3)
            self.assertIsNone(discover.check_stored())
        with patch.object(subprocess, "run", side_effect=FileNotFoundError) as run:
            self.assertEqual(catalog.load().serial, 3)
            run.assert_not_called()
            self.assertIn("signature", discover.check_stored())
        self.assertEqual(publish(3, [SERIES]), 3)
        self.apply.assert_called_once_with()
        util.write_json(path, {"serial": 3, "for": [SERIES]})
        self.assertIn("signature", discover.check_stored())
        self.apply.reset_mock()
        self.assertEqual(publish(3, [SERIES]), 3)
        self.assertIsNone(discover.check_stored())
        self.assertEqual(path.read_bytes(), self.responses[CATALOG])
        self.apply.assert_called_once_with()
        with catalog.edit_config() as doc:
            doc["models"]["mine"] = {"provider": "mistral", "wire": "own", "name": "Mine", "context": 200000}
        saved = path.read_bytes()
        self.assertEqual(publish(5, [SERIES], name="mine"), 3)
        self.assertEqual(discover.saved()["errors"]["catalog"], "catalog update: model key mine is already in use")
        self.assertEqual((path.read_bytes(), catalog.load().serial), (saved, 3))
        self.apply.side_effect = util.CharmerError("the running gateway did not take the change")
        self.assertEqual(publish(6, [SERIES]), 6)
        self.assertIn("did not take the change", discover.saved()["errors"]["catalog"])
        self.assertEqual(catalog.load().serial, 6)
