"""Set CHARMER_TEST_GATEWAY to the built binary, then run on Linux:

bwrap --unshare-net --dev-bind / / --die-with-parent python3 tools/test.py tests/e2e/gateway.py
"""

import hashlib
import http.client
import http.server
import json
import os
import socket
import subprocess
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path

HOST = "127.0.0.1"
TOKEN = "a" * 64


def stream(events):
    return "".join(f"data: {json.dumps(event)}\n\n" for event in events) + "data: [DONE]\n\n"


def completion(deltas, finish):
    events = []
    for delta in [{"role": "assistant"}, *deltas, {}]:
        events.append({"id": "c1", "model": "wire-b", "object": "chat.completion.chunk",
                       "choices": [{"index": 0, "delta": delta}]})
    events[-1]["choices"][0]["finish_reason"] = finish
    events.append({"choices": [], "usage": {"prompt_tokens": 1, "completion_tokens": 2}})
    return stream(events)


def events(text):
    return [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: {")]


class Upstream(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.last = self.path, self.headers, body
        status, payload = self.server.reply
        sse = isinstance(payload, str)
        data = (payload if sse else json.dumps(payload)).encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/event-stream" if sse else "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def config(root, port, url, server_id, wire):
    entry = {"id": wire, "object": "model", "created": 1, "owned_by": "openai", "type": "openai",
             "display_name": wire, "context_length": 272000, "max_completion_tokens": 128000,
             "thinking": {"levels": ["low", "high"]}}
    catalog = root / f"models-{wire}.json"
    catalog.write_text(json.dumps({"codex-pro": [entry], "codex-team": [entry], "codex-plus": [entry]}))
    claude = {"name": "fakeclaude", "base-url": url, "keys": [{"api-key": "fixture-a"}],
              "headers": {"x-api-key": "fixture-a"},
              "models": [{"name": "wire-a", "alias": "charmer-a-high", "force-mapping": True}]}
    chat = {"name": "fakechat", "base-url": url + "/v1", "keys": [{"api-key": "fixture-b"}],
            "models": [{"name": "wire-b", "alias": "charmer-b", "force-mapping": True,
                        "thinking": {"levels": ["low", "high", "max"]}}]}
    codex = {"name": "openai", "base-url": url + "/v1", "disable-image-generation": "passthrough",
             "keys": [{"api-key": "fixture-c", "disable-codex-cloaking": True}],
             "models": [{"name": "gpt-fixture", "alias": "charmer-c-high", "force-mapping": True,
                         "thinking": {"levels": ["low", "high"]}}]}
    aliases = {"codex": [{"name": wire, "alias": f"charmer-{wire}-high", "force-mapping": True, "fork": False}]}
    rules = [{"models": [{"name": "charmer-a-high", "protocol": "claude"}], "params": {"output_config.effort": "high"}},
             {"models": [{"name": "charmer-c-high", "protocol": "codex"}], "params": {"reasoning.effort": "high"}}]
    doc = {"config-version": 8, "models": {"catalog": str(catalog)},
           "server": {"server-id": server_id, "host": HOST, "port": port, "commercial-mode": True,
                      "kv-store": {"disabled": True}, "response-compression": {"enabled": False}},
           "management": {"allow-remote": False, "secret-key": "", "disable-control-panel": True},
           "access": {"api-keys": [TOKEN]},
           "routing": {"retry": {"request-retry": 0, "max-retry-credentials": 1}, "cooldown": {"disable-cooling": True}},
           "requests": {"payload": {"override": rules}},
           "api-keys": {"claude": [claude], "codex": [codex], "openai-compatibility": [chat]},
           "oauth": {"auth-dir": str(root / "auth"), "model-alias": aliases,
                     "providers": {"codex": {"header-defaults": {"user-agent": "codex-tui/0.179.0 (fixture)"}}}}}
    sentinel = "charmer-render-" + hashlib.sha256(json.dumps(doc, sort_keys=True).encode()).hexdigest()[:8]
    doc["api-keys"]["openai-compatibility"].append({
        "name": "charmer-render", "base-url": "http://127.0.0.1:9/v1", "keys": [],
        "models": [{"name": "charmer-render", "alias": sentinel, "force-mapping": True}]})
    return doc, sentinel


class Gateway(unittest.TestCase):
    def setUp(self):
        self.assertEqual({name for _, name in socket.if_nameindex()}, {"lo"}, "run with bwrap --unshare-net")
        self.binary = Path(os.environ["CHARMER_TEST_GATEWAY"]).resolve()
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.auth = self.root / "auth"
        self.auth.mkdir(mode=0o700)
        self.path = self.root / "gateway.json"
        self.server_id = str(uuid.uuid4())
        record = self.auth / "codex-pro.json"
        record.write_text(json.dumps({"type": "codex", "email": "fake@example.invalid", "plan_type": "pro",
                                      "access_token": "fake", "account_id": "fixture", "expired": "2099-01-01T00:00:00Z"}))
        record.chmod(0o600)
        self.initial_auth = {record.name: record.stat().st_mtime_ns}
        self.up = self.enterContext(http.server.HTTPServer((HOST, 0), Upstream))
        thread = threading.Thread(target=self.up.serve_forever, args=(0.05,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.up.shutdown)
        with socket.socket() as sock:
            sock.bind((HOST, 0))
            self.port = sock.getsockname()[1]
        self.write("gpt-first")
        start = time.monotonic()
        self.gateway = self.start()
        self.wait_ready("gpt-first", start + 1)

    def write(self, wire):
        doc, self.sentinel = config(self.root, self.port, f"http://{HOST}:{self.up.server_port}", self.server_id, wire)
        self.raw = json.dumps(doc, sort_keys=True, indent=1).encode()
        temp = self.path.with_suffix(".tmp")
        temp.write_bytes(self.raw)
        temp.chmod(0o600)
        temp.replace(self.path)

    def start(self):
        with (self.root / "gateway.log").open("ab") as log:
            proc = subprocess.Popen([self.binary, "--config", self.path, "--local-model"], cwd=self.root,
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
        required = {self.sentinel, f"charmer-{wire}-high", "charmer-a-high", "charmer-b", "charmer-c-high"}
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
        self.fail(f"not ready: missing {required - ids}\n{(self.root / 'gateway.log').read_text()[-1400:]}")

    def message(self, model, reply, **extra):
        self.up.reply = reply
        self.up.last = None
        body = {"model": model, "max_tokens": 4096, "messages": [{"role": "user", "content": "hi"}], **extra}
        response = self.call("/v1/messages", body)
        self.assertIsNotNone(self.up.last, response)
        return response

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
                    code, text = self.message("charmer-c-high", (status, payload), stream=streaming)
                    path, _, body = self.up.last
                    self.assertEqual((path, body["reasoning"]["effort"]), ("/v1/responses", "high"))
                    if streaming and payload == late:
                        self.assertEqual(code, 200, text)
                        self.assertEqual(events(text)[-1], expected)
                    else:
                        self.assertEqual(code, 400, text)
                        self.assertEqual(json.loads(text), expected)
