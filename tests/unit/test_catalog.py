import json
import os
import tempfile
import unittest
import uuid
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from charmer import __version__, catalog, util
from charmer.util import CharmerError

DATA = Path(catalog.__file__).parent / "data"
SERIES = __version__.rsplit(".", 1)[0]
PROVIDER = {"name": "Workshop", "kind": "openai", "base_url": "https://llm.example/v1"}
MODEL = {"name": "Test model", "provider": "mistral", "wire": "test", "context": 200000}


class CatalogTest(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"HOME": home}))
        self.path = util.config_dir() / "charmer.json"

    def test_shipped_catalog(self):
        def unique(pairs):
            self.assertEqual(len(dict(pairs)), len(pairs))
            return dict(pairs)

        json.loads((DATA / "catalog.json").read_text(), object_pairs_hook=unique)
        cat = catalog.load()
        self.assertEqual((cat.serial, cat.codex["version"]), (1, "0.179.0"))
        # The pinned gateway does not know these yet. Drop an entry once its own list has it.
        self.assertEqual([m["id"] for m in cat.gateway_models["claude"]], ["claude-opus-5-6", "claude-sonnet-5-6"])
        self.assertEqual(cat.gateway_models["codex"], [])
        self.assertEqual((len(cat.providers), len(cat.presets), len(cat.models)), (8, 13, 27))
        self.assertEqual(cat.models["astra"]["context"], 922000)
        self.assertEqual(cat.models["astra-6.2"]["wire"], "gpt-6.2-astra")
        self.assertEqual(cat.models["or-kimi"]["family"], "moonshot")
        self.assertEqual(cat.providers["kimi"]["strip"], ["thinking"])
        self.assertEqual((cat.providers["kimi"]["billing"], cat.providers["qwen"]["billing"]), ("plan", "plan"))
        self.assertEqual(cat.providers["openai"]["via"], "account")
        self.assertNotIn("max", cat.models["muse"]["efforts"])
        for name, preset in cat.presets.items():
            catalog.check_provider(dict(preset, id=name))
        self.assertFalse(cat.aliases.keys() & cat.models.keys())
        self.assertEqual(catalog.resolve(cat, "muse-contributor"), "muse-ember")
        self.assertEqual(len({(m["provider"], m["wire"]) for m in cat.models.values()}), len(cat.models))
        names = [catalog.alias(s) for key in cat.models for s in catalog.all_selectors(cat, [key])]
        self.assertEqual(len(names), len(set(names)))
        self.assertFalse(set(names) & set(cat.providers["anthropic"]["passthrough"]))

    def test_seeds_with_every_provider_connected(self):
        cat = catalog.load()
        roles = util.read_json(DATA / "roles.json")["roles"]
        connected = {name: p.get("via", "key") for name, p in cat.providers.items()}
        self.assertEqual(set(cat.profiles), {"balanced", "max", "economy", "openai", "openrouter", "claude", "direct"})
        self.assertEqual(cat.profiles["direct"]["agents"], {})
        for name, profile in cat.profiles.items():
            self.assertIs(profile["seed"], True)
            self.assertTrue(profile["agents"].keys() <= roles.keys())
            for slot, refs in {"lead": profile["lead"], **profile["agents"]}.items():
                providers = set()
                for ref in [refs] if isinstance(refs, str) else refs:
                    key, _, effort = ref.partition(":")
                    model = cat.models[catalog.resolve(cat, key)]
                    providers.add(model["provider"])
                    self.assertTrue(catalog.ready(cat, key, connected))
                    if slot == "lead":
                        self.assertTrue(model["lead"])
                    else:
                        self.assertNotEqual(effort, "ultracode")
                    self.assertTrue(catalog.selector(cat, key, effort or None))
                if name == "balanced":
                    self.assertTrue({"anthropic", "openai", "openrouter"} <= providers)
                if name in ("claude", "openai", "openrouter"):
                    self.assertEqual(providers, {"anthropic" if name == "claude" else name})
            if find_spec("charmer.profiles"):
                from charmer import profiles
                lineup = profiles.evaluate(profile, cat, connected)
                self.assertTrue(lineup.lead)
                self.assertEqual(len(lineup.agents), len(profile["agents"]))

    def test_read_only_defaults_and_locked_edit(self):
        self.assertEqual(catalog.config()["settings"], catalog.SETTINGS_DEFAULTS)
        self.assertFalse(self.path.exists())
        with catalog.edit_config() as doc:
            server = doc["server_id"]
            self.assertEqual(uuid.UUID(server).version, 4)
            with self.assertRaises(CharmerError), util.lock(self.path.with_suffix(".json.lock"), wait=0):
                self.fail("config lock not held")
            doc["settings"]["env_keep"].append("MY_VARIABLE")
        self.assertEqual(catalog.SETTINGS_DEFAULTS["env_keep"], [])
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(RuntimeError), catalog.edit_config() as doc:
            doc.clear()
            raise RuntimeError
        with catalog.edit_config() as doc:
            self.assertEqual(doc["server_id"], server)
            self.assertEqual(doc["settings"]["env_keep"], ["MY_VARIABLE"])

    def test_settings(self):
        for key, value in (("port", 80), ("compact_percent", 96), ("window_ceiling", 800001),
                           ("review_rounds", True), ("key_file", "relative"), ("env_keep", ["bad"]),
                           ("proxy", "http://user@proxy:1234"), ("proxy", "socks5://proxy")):
            with self.subTest(key=key), self.assertRaises(CharmerError), catalog.edit_config() as doc:
                doc["settings"][key] = value
        self.assertFalse(self.path.exists())

    def test_saving_checks_the_whole_file_and_adds_nothing(self):
        with self.assertRaises(CharmerError), catalog.edit_config() as doc:
            doc["models"]["opus"] = dict(MODEL, wire="other")
        self.assertFalse(self.path.exists())
        with catalog.edit_config() as doc:
            doc["models"]["mine"] = dict(MODEL)
        self.assertEqual(util.read_json(self.path)["models"], {"mine": MODEL})

    def test_old_or_foreign_catalog_ignored(self):
        for update in ({"serial": 1, "for": [SERIES], "codex": {"version": "old"}},
                       {"serial": 2, "for": ["2.6"], "codex": {"version": "old"}}):
            util.write_json(catalog.update_path(), update)
            self.assertEqual(catalog.load().codex["version"], "0.179.0")

    def test_merge_and_displacement(self):
        util.write_json(catalog.update_path(), {
            "serial": 2, "for": [SERIES], "codex": {"version": "1.0", "user_agent": "client/1.0"},
            "providers": {"work": PROVIDER}, "models": {"fresh": dict(MODEL, provider="work")},
            "profiles": {"balanced": {"lead": "fresh"}}, "gateway_models": {"codex": [{"id": "new"}]},
        })
        with catalog.edit_config() as doc:
            doc["providers"] = {"work": {"key_name": "WORK_KEY"}, "openai": {"via": "key"},
                                "mistral": {"disabled": True}, "own": {**PROVIDER, "family": "local"}}
            doc["models"] = {"mine": dict(MODEL, provider="work"), "local": dict(MODEL, provider="own"),
                             "old": dict(MODEL, wire="mistral-5-nano")}
            doc["profiles"]["balanced"] = {"lead": "mine"}
            doc["gateway_models"] = {"codex": [{"id": "mine"}]}
        cat = catalog.load()
        self.assertEqual((cat.serial, cat.codex["version"]), (2, "1.0"))
        self.assertEqual(cat.providers["work"]["key_name"], "WORK_KEY")
        self.assertEqual(cat.providers["openai"]["via"], "key")
        self.assertEqual(cat.providers["openai"]["key_name"], "PLATFORM_OPENAI_API_KEY")
        self.assertEqual(cat.profiles["balanced"], {"lead": "mine"})
        self.assertEqual(cat.gateway_models["codex"], [{"id": "new"}, {"id": "mine"}])
        self.assertNotIn("mine", cat.models)
        self.assertEqual(catalog.resolve(cat, "mine"), "fresh")
        self.assertEqual(catalog.resolve(cat, "old"), "mistral-nano")
        self.assertFalse(catalog.ready(cat, "old", cat.providers))
        self.assertFalse(catalog.ready(cat, "mine", {}))
        self.assertEqual(cat.models["local"], dict(MODEL, provider="own", key="local", family="local",
                                                   lead=False, floating=False, efforts=[], default_effort=None))
        self.assertEqual(catalog.all_selectors(cat, ["local", "mine"]), ["charmer-local", "charmer-fresh"])

    def test_bad_user_entries_are_refused(self):
        for change in (
            {"providers": {"deepseek": {"base_url": "https://other.example"}}},
            {"providers": {"deepseek": {"via": "account"}}},
            {"providers": {"local": dict(PROVIDER, kind="anthropic")}},
            {"models": {"local": dict(MODEL, provider="missing")}},
            {"models": {"sol": MODEL}},
            {"models": {"sol-high": MODEL}},
            {"models": {"muse-contributor": MODEL}},
        ):
            util.write_json(self.path, change)
            with self.subTest(change=change), self.assertRaises(CharmerError):
                catalog.load()

    def test_endpoint_rules(self):
        for url in ("http://localhost:8000", "http://[::1]", "http://127.0.0.1/v1", "http://10.2.3.4",
                    "http://[fd00::2]", "http://box", "http://gpu.lan", "http://box.local",
                    "http://box.home.arpa", "http://a.internal", "https://example.org/v1"):
            with self.subTest(url=url):
                catalog.check_provider(dict(PROVIDER, base_url=url))
        for url in ("http://example.org", "http://8.8.8.8", "http://0.0.0.0", "https://[::]", "ftp://box",
                    "https://u:p@host", "https://host?", "https://host/#x", "https://metadata.google.internal",
                    "https://100.100.100.200", "http://169.254.169.254", "http://[::ffff:169.254.1.2]",
                    "https://[fd00:ec2::254]", "https://[fe80::1]", "https://224.1.2.3", "http://2130706433",
                    "https://host:0", "http://127.0.0.1:18317", "https://host:99999", "https://[::1"):
            with self.subTest(url=url), self.assertRaises(CharmerError):
                catalog.check_provider(dict(PROVIDER, base_url=url))
        with self.assertRaises(CharmerError):
            catalog.check_provider(dict(PROVIDER, base_url="http://box.lan", key_name="TEST_KEY"))
        with self.assertRaises(CharmerError):
            catalog.check_provider(dict(PROVIDER, key_name="TEST_KEY", listing={"auth": True, "url": "http://box"}))
        box = dict(PROVIDER, base_url="http://localhost:19000")
        util.write_json(self.path, {"settings": {"port": 19000}, "providers": {"box": box}})
        with self.assertRaisesRegex(CharmerError, "gateway"):
            catalog.load()

    def test_key_names_cannot_change_origin_on_edit_or_load(self):
        key = "OPENROUTER_CLAUDE_API_KEY"
        for providers, name, owner in (
            ({"other": dict(PROVIDER, key_name=key)}, key, "openrouter"),
            ({"deepseek": {"key_name": key}}, key, "openrouter"),
            ({"openrouter": {"key_name": "MY_KEY"}, "other": dict(PROVIDER, key_name=key)}, key, "openrouter"),
            ({"other": dict(PROVIDER, key_name="PLATFORM_OPENAI_API_KEY")}, "PLATFORM_OPENAI_API_KEY", "openai"),
            ({"one": dict(PROVIDER, key_name="MY_KEY"),
              "two": dict(PROVIDER, key_name="MY_KEY", base_url="https://llm.example:8443")}, "MY_KEY", "one"),
        ):
            with self.subTest(providers=providers):
                error = f"key {name} already belongs to {owner}"
                util.write_json(self.path, {"providers": {}})
                with self.assertRaisesRegex(CharmerError, error), catalog.edit_config() as doc:
                    doc["providers"] = providers
                self.assertEqual(util.read_json(self.path), {"providers": {}})
                util.write_json(self.path, {"providers": providers})
                with self.assertRaisesRegex(CharmerError, error):
                    catalog.load()

    def test_same_origin_allows_key_reuse_without_saving_generated_fields(self):
        providers = {"one": dict(PROVIDER, key_name="MY_KEY"),
                     "two": dict(PROVIDER, key_name="MY_KEY", base_url="https://LLM.example:443/v2")}
        with catalog.edit_config() as doc:
            doc["providers"] = providers
        self.assertEqual(catalog.load().providers["two"]["key_name"], "MY_KEY")
        self.assertEqual(catalog.config()["providers"]["one"], dict(PROVIDER, key_name="MY_KEY"))

    def test_authenticated_listing_stays_on_the_provider_origin(self):
        provider = dict(PROVIDER, key_name="MY_KEY")
        catalog.check_provider(dict(provider, listing={"auth": True, "url": "https://LLM.example:443/models"}))
        for url in ("https://other.example/models", "https://llm.example:8443/models"):
            with self.subTest(url=url), self.assertRaisesRegex(CharmerError, "model list"):
                catalog.check_provider(dict(provider, listing={"auth": True, "url": url}))
            catalog.check_provider(dict(provider, listing={"auth": False, "url": url}))

    def test_keys_and_names(self):
        for name in ("KEY", "A" * 64, "USER_2_API_KEY"):
            catalog.check_provider(dict(PROVIDER, key_name=name))
        for name in ("AB", "A" * 65, "1ABC", "A-B", "_AB", "aBC", "CLAUDE_A", "CHARMER_B", "ANTHROPIC_C"):
            with self.subTest(name=name), self.assertRaises(CharmerError):
                catalog.check_provider(dict(PROVIDER, key_name=name))
        rule = "1–41 lowercase letters.*digits.*hyphens.*starting with a letter"
        for name in ("a.b", "A", "9a", "a_b", "a" * 42):
            with self.assertRaisesRegex(CharmerError, rule):
                catalog.check_provider(dict(PROVIDER, id=name))
            with self.assertRaisesRegex(CharmerError, rule):
                catalog.check_model(dict(MODEL, key=name))
        util.write_json(self.path, {"models": {"Bad": MODEL}})
        with self.assertRaisesRegex(CharmerError, rule):
            catalog.load()

    def test_wire_and_model_shape(self):
        for wire in ("~a/b-latest", "x:free", "A" * 128):
            catalog.check_model(dict(MODEL, wire=wire))
        for wire in ("", "a b", "a\n", "é", "a" * 129):
            with self.assertRaises(CharmerError):
                catalog.check_model(dict(MODEL, wire=wire))
        for fields in ({"context": True}, {"lead": True, "context": 99999}, {"efforts": ["ultracode"]},
                       {"efforts": ["high"], "default_effort": "low"}, {"provider": ""}):
            with self.assertRaises(CharmerError):
                catalog.check_model(MODEL | fields)

    def test_alias_limit_and_loop(self):
        cat = catalog.load()
        cat.aliases.update({str(i): str(i + 1) for i in range(8)})
        cat.aliases["8"] = "sol"
        self.assertEqual(catalog.resolve(cat, "1"), "sol")
        with self.assertRaises(CharmerError):
            catalog.resolve(cat, "0")
        cat.aliases["8"] = "1"
        with self.assertRaises(CharmerError):
            catalog.resolve(cat, "1")
        with self.assertRaises(CharmerError):
            catalog.resolve(cat, "missing")

    def test_selectors_and_payload_rules(self):
        cat = catalog.load()
        for key, expected, rule in (
            ("opus", "claude-opus-5-6", None),
            ("astra", "charmer-astra-max", ("codex", "reasoning.effort", "max")),
            ("kimi-code", "charmer-kimi-code-max", ("claude", "output_config.effort", "max")),
            ("mistral-flash", "charmer-mistral-flash", None),
        ):
            self.assertEqual(catalog.effort_rule(cat, key, "max"), rule)
            for tokens, suffix in ((200000, ""), (200001, "[1m]")):
                cat.models[key]["context"] = tokens
                value = catalog.selector(cat, key, "max")
                self.assertEqual(value, expected + suffix)
                self.assertEqual(catalog.alias(value), expected)
        self.assertEqual(catalog.selector(cat, "muse-contributor", None), "charmer-muse-ember-high[1m]")
        self.assertEqual(catalog.selector(cat, "or-opus", "ultracode"), "charmer-or-opus-xhigh[1m]")
        self.assertEqual(catalog.all_selectors(cat, ["or-opus"]), ["charmer-or-opus-high[1m]", "charmer-or-opus-xhigh[1m]"])
        with self.assertRaises(CharmerError):
            catalog.selector(cat, "muse", "max")

    def test_efforts_sorted_in_canonical_order(self):
        with catalog.edit_config() as doc:
            doc["models"]["ordered"] = dict(MODEL, efforts=["high", "low", "max", "xhigh"], default_effort="high")
            doc["models"]["mixed"] = dict(MODEL, wire="test2",
                                          efforts=["zeta", "max", "medium", "alpha", "low", "xhigh", "high"],
                                          default_effort="high")
        cat = catalog.load()
        self.assertEqual(cat.models["ordered"]["efforts"], ["low", "high", "xhigh", "max"])
        self.assertEqual(cat.models["mixed"]["efforts"], ["low", "medium", "high", "xhigh", "max", "alpha", "zeta"])

    def test_provider_billing_validation(self):
        for billing in ("api", "plan"):
            catalog.check_provider(dict(PROVIDER, billing=billing))
            catalog.check_provider(dict(PROVIDER, key_name="MY_KEY", billing=billing))
        for bad in (None, "", "sub", "local", "api$", "Plan", False, 1, [], {}):
            with self.subTest(billing=bad), self.assertRaisesRegex(CharmerError, "provider billing must be api or plan"):
                catalog.check_provider(dict(PROVIDER, billing=bad))
