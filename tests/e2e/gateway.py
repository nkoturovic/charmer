"""Real gateway checks in the network-less test runner."""

import http.client
import json
import os
import socket
import subprocess
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from charmer import catalog, gateway, util
from tests.e2e.fixture import HOST, KEY, Server, completion, stream

TOKEN = "a" * 64


def events(text):
    return [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: {")]


def routes(url, wire):
    cat = catalog.load()
    cat.providers = {
        "a": dict(id="a", kind="anthropic", key_name="KEY_A", key_header="x-api-key", base_url=url,
                  passthrough=cat.providers["anthropic"]["passthrough"], disabled=False),
        "b": dict(id="b", kind="openai", key_name="KEY_B", base_url=url + "/v1", disabled=False),
        "openai": dict(id="openai", kind="chatgpt-account", key=dict(name="KEY_C", base_url=url + "/v1"), disabled=False),
    }
    cat.models = {}
    for key, provider, name in [("a", "a", "wire-a"), ("b", "b", "wire-b"), (wire, "openai", wire)]:
        cat.models[key] = dict(key=key, name=name, provider=provider, wire=name, family=provider, context=500000,
                               efforts=["low", "high"], default_effort="high", lead=True, floating=False)
    return cat


def registry(root, wire):
    entry = {"id": wire, "object": "model", "created": 1, "owned_by": "openai", "type": "openai",
             "display_name": wire, "context_length": 272000, "max_completion_tokens": 128000,
             "thinking": {"levels": ["low", "high"]}}
    catalog = root / f"models-{wire}.json"
    catalog.write_text(json.dumps({"codex-pro": [entry], "codex-team": [entry], "codex-plus": [entry]}))
    return str(catalog)


class GatewayCase(unittest.TestCase):
    via = "account"
    agents = ()

    def setUp(self):
        self.assertEqual({name for _, name in socket.if_nameindex()}, {"lo"}, "run with bwrap --unshare-net")
        self.binary = Path(os.environ["CHARMER_TEST_GATEWAY"]).resolve()
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, HOME=str(self.root), CHARMER_GATEWAY_BIN=str(self.binary)))
        self.auth = util.private_dir(util.data_dir() / "auth")
        self.path = gateway.config_path()
        util.write_private(gateway.token_path(), TOKEN + "\n")
        self.server_id = str(uuid.uuid4())
        record = self.auth / "codex-pro.json"
        record.write_text(json.dumps({"type": "codex", "email": "fake@example.invalid", "plan_type": "pro",
                                      "access_token": "fake", "account_id": "fixture", "expired": "2099-01-01T00:00:00Z"}))
        record.chmod(0o600)
        self.initial_auth = {record.name: record.stat().st_mtime_ns}
        self.up = self.enterContext(Server(self.root))
        with socket.socket() as sock:
            sock.bind((HOST, 0))
            self.port = sock.getsockname()[1]
        with catalog.edit_config() as config:
            config["settings"].update(port=self.port, auto_refresh=False)
        wire = "gpt-first" if self.via == "account" else "gpt-fixture"
        self.write(wire)
        start = time.monotonic()
        self.gateway = self.start()
        self.wait_ready(wire, start + 1)

    def write(self, wire):
        self.cat = routes(self.up.url, wire)
        for role in self.agents:
            self.cat.models[role] = dict(self.cat.models["b"], key=role, wire="wire-" + role, lead=False)
        keys = {"KEY_A": KEY, "KEY_B": "fixture-b", "KEY_C": "fixture-c"}
        connected = {"a": "key", "b": "key", "openai": self.via}
        settings = dict(port=self.port, token=TOKEN, server_id=self.server_id, catalog=registry(self.root, wire))
        doc, self.sentinel = gateway.render(self.cat, keys, connected, settings)
        self.raw = util.dump_json(doc).encode()
        util.write_private(self.path, self.raw)

    def tearDown(self):
        if self.gateway.poll() is None:
            self.gateway.terminate()
            self.gateway.wait(timeout=10)
        # Includes both redirected streams and any files written by the gateway itself.
        for log in self.logs.rglob("*.log"):
            data = log.read_bytes()
            self.assertFalse(any(value.encode() in data for value in (KEY, "fixture-b", "fixture-c", TOKEN)),
                             "gateway output contained a fixture credential")

    def start(self):
        self.logs = util.private_dir(self.root / "gateway")
        with (self.logs / "output.log").open("ab") as log:
            proc = subprocess.Popen([self.binary, "--config", self.path, "--local-model"], cwd=self.logs,
                                    env={"HOME": str(self.root), "PATH": "/usr/bin:/bin"}, stdin=subprocess.DEVNULL,
                                    stdout=log, stderr=log)
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        return proc

    def call(self, path, body=None, token=TOKEN):
        conn = http.client.HTTPConnection(HOST, self.port, timeout=3)
        headers = {"Authorization": "Bearer " + token} if token else {}
        try:
            if body is not None:
                headers.update({"Content-Type": "application/json", "anthropic-version": "2023-06-01"})
                conn.request("POST", path, json.dumps(body), headers)
            else:
                conn.request("GET", path, headers=headers)
            response = conn.getresponse()
            return response.status, response.read().decode()
        finally:
            conn.close()

    def wait_ready(self, wire, end):
        ids = set()
        required = {self.sentinel, f"charmer-{wire}-high", "charmer-a-high", "charmer-b"}
        while time.monotonic() < end and self.gateway.poll() is None:
            try:
                if self.call("/healthz", token=None)[0] == 200:
                    status, text = self.call("/v1/models")
                    self.assertEqual(status, 200)
                    ids = {row["id"] for row in json.loads(text)["data"]}
                    if required <= ids and time.monotonic() < end:
                        return
            except ConnectionRefusedError:
                pass
            time.sleep(0.02)
        self.fail(f"not ready: missing {required - ids}; exit={self.gateway.poll()}")

    def message(self, model, reply, **extra):
        self.up.reply = reply
        self.up.last = None
        body = {"model": model, "max_tokens": 4096, "messages": [{"role": "user", "content": "hi"}], **extra}
        response = self.call("/v1/messages", body)
        self.assertIsNotNone(self.up.last, response)
        return response


class Gateway(GatewayCase):
    def test_lifecycle(self):
        self.assertEqual(self.call("/v1/models", token=None)[0], 401)
        for path in ("/v0/management/auth-files", "/v8/management/credentials"):
            self.assertEqual(self.call(path)[0], 404)
        self.assertNotEqual(self.start().wait(timeout=2), 0)
        self.assertEqual(self.path.read_bytes(), self.raw)
        for wire in ("gpt-second", "gpt-third"):
            self.write(wire)
            self.wait_ready(wire, time.monotonic() + 2)
            self.assertEqual(self.path.read_bytes(), self.raw)
        self.gateway.terminate()
        self.assertEqual(self.gateway.wait(timeout=10), 0)
        self.assertEqual({p.name: p.stat().st_mtime_ns for p in self.auth.iterdir()}, self.initial_auth)

    def test_routes(self):
        reply = {"id": "m1", "type": "message", "role": "assistant", "model": "wire-a", "stop_reason": "end_turn",
                 "content": [{"type": "text", "text": "ok"}], "usage": {"input_tokens": 1, "output_tokens": 1}}
        status, text = self.message("charmer-a-high", (200, reply))
        self.assertEqual(status, 200, text)
        path, headers, body = self.up.last
        self.assertTrue(path.startswith("/v1/messages"))
        self.assertEqual(headers.get("Authorization"), "Bearer fixture-a")
        self.assertEqual(headers.get("x-api-key"), "fixture-a")
        self.assertEqual((body["model"], body["output_config"]["effort"]), ("wire-a", "high"))
        chunks = [{"type": "thinking", "thinking": [{"type": "text", "text": "why"}]}, {"type": "text", "text": "ok"}]
        status, text = self.message("charmer-b", (200, completion([{"content": chunks}], "stop")), stream=True,
                                    thinking={"type": "enabled", "budget_tokens": 2048})
        self.assertEqual(status, 200, text)
        path, headers, body = self.up.last
        self.assertEqual((path, headers.get("Authorization")), ("/v1/chat/completions", "Bearer fixture-b"))
        self.assertEqual((body["model"], body["reasoning_effort"]), ("wire-b", "low"))
        deltas = [e["delta"] for e in events(text) if e["type"] == "content_block_delta"]
        self.assertEqual([d.get("text", d.get("thinking")) for d in deltas], ["why", "ok"])

        choice = {"message": {"role": "assistant", "content": chunks}, "finish_reason": "stop"}
        status, text = self.message("charmer-b", (200, {"model": "wire-b", "choices": [choice]}))
        self.assertEqual(status, 200, text)
        self.assertEqual(json.loads(text)["content"], [{"type": "thinking", "thinking": "why"}, chunks[1]])

    def test_parallel_tools(self):
        def call(key, args, **index):
            fn = {"name": "tool_" + key, "arguments": args}
            return {"id": "call_" + key, "type": "function", "function": fn, **index}

        cases = {
            "interleaved": [[call("a", '{"k":')], [call("b", '{"k":')],
                            [{"id": "call_a", "function": {"arguments": '"a"}'}}],
                            [{"id": "call_b", "function": {"arguments": '"b"}'}}]],
            "omitted first": [[call("a", '{"k":"a"}')], [call("b", '{"k":"b"}', index=0)]],
            "explicit first": [[call("a", '{"k":"a"}', index=1), call("b", '{"k":"b"}')]],
        }
        for name, calls in cases.items():
            with self.subTest(name=name):
                reply = completion([{"tool_calls": row} for row in calls], "tool_calls")
                status, text = self.message("charmer-b", (200, reply), stream=True)
                self.assertEqual(status, 200, text)
                blocks = {}
                for e in events(text):
                    if e["type"] == "content_block_start":
                        b = e["content_block"]
                        blocks[e["index"]] = [b["id"], b["name"], ""]
                    if e["type"] == "content_block_delta":
                        blocks[e["index"]][2] += e["delta"]["partial_json"]
                self.assertEqual(list(blocks.values()), [[f"call_{k}", f"tool_{k}", f'{{"k":"{k}"}}'] for k in "ab"], text)
                self.assertEqual(events(text)[-2]["delta"]["stop_reason"], "tool_use")


class CodexKey(GatewayCase):
    via = "key"

    def test_codex_overflow(self):
        error = {"type": "invalid_request_error", "code": "context_length_exceeded", "message": "input too long"}
        failed = {"type": "response.failed", "response": {"error": error}}
        created = {"type": "response.created", "response": {"id": "r1", "model": "gpt-fixture"}}
        delta = {"type": "response.output_text.delta", "item_id": "a", "output_index": 0, "content_index": 0, "delta": "hi"}
        late = stream([created, delta, {"type": "error", "error": error}])
        expected = {"type": "error", "error": {"type": "invalid_request_error", "message": "prompt is too long"}}
        for streaming in (True, False):
            for status, payload in ((400, {"error": error}), (413, {"error": error}), (200, stream([failed])), (200, late)):
                with self.subTest(streaming=streaming, status=status, payload=payload):
                    code, text = self.message("charmer-gpt-fixture-high", (status, payload), stream=streaming)
                    path, _, body = self.up.last
                    self.assertEqual((path, body["reasoning"]["effort"]), ("/v1/responses", "high"))
                    if streaming and payload == late:
                        self.assertEqual(code, 200, text)
                        self.assertEqual(events(text)[-1], expected)
                    else:
                        self.assertEqual(code, 400, text)
                        self.assertEqual(json.loads(text), expected)
