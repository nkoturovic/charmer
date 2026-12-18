"""Loopback upstream for the gateway, client contract and installed journeys."""

import http.server
import json
import re
import ssl
import subprocess
import threading
import time

HOST = "127.0.0.1"
KEY = "fixture-a"


def stream(events):
    return "".join(f"data: {json.dumps(event)}\n\n" for event in events) + "data: [DONE]\n\n"


def completion(deltas, finish, model="wire-b"):
    events = []
    for delta in [{"role": "assistant"}, *deltas, {}]:
        events.append({"id": "c1", "model": model, "object": "chat.completion.chunk",
                       "choices": [{"index": 0, "delta": delta}]})
    events[-1]["choices"][0]["finish_reason"] = finish
    events.append({"choices": [], "usage": {"prompt_tokens": 1, "completion_tokens": 2}})
    return stream(events)


def message(body, blocks, stop="end_turn", tokens=12):
    msg = {"id": f"msg_{time.monotonic_ns()}", "type": "message", "role": "assistant", "model": body["model"],
           "content": blocks, "stop_reason": stop, "stop_sequence": None,
           "usage": {"input_tokens": tokens, "output_tokens": 7}}
    if not body.get("stream"):
        return msg
    events = []

    def emit(kind, **fields):
        events.append(f"event: {kind}\ndata: {json.dumps(dict(type=kind, **fields))}\n\n")

    emit("message_start", message=dict(msg, content=[], stop_reason=None))
    for i, b in enumerate(blocks):
        start, delta = b, None
        if b["type"] == "text":
            start, delta = dict(b, text=""), {"type": "text_delta", "text": b["text"]}
        elif b["type"] == "tool_use":
            start, delta = dict(b, input={}), {"type": "input_json_delta", "partial_json": json.dumps(b["input"])}
        emit("content_block_start", index=i, content_block=start)
        if delta:
            emit("content_block_delta", index=i, delta=delta)
        emit("content_block_stop", index=i)
    emit("message_delta", delta={"stop_reason": stop, "stop_sequence": None}, usage={"output_tokens": 7})
    emit("message_stop")
    return "".join(events)


def agents(roles):
    return [{"type": "tool_use", "name": "Agent", "id": f"toolu_{i}",
             "input": {"description": role, "subagent_type": role, "prompt": f"Reply exactly: marker-{role}."}}
            for i, role in enumerate(roles)]


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.respond({})

    def do_POST(self):
        self.respond(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))

    def respond(self, body):
        server = self.server
        with server.lock:
            server.last = self.path, self.headers, body
            text = json.dumps(body.get("messages", []))
            row = dict(path=self.path, model=body.get("model"), stream=body.get("stream"),
                       auth=[k.lower() for k in self.headers if k.lower() in ("authorization", "x-api-key")],
                       keyed=KEY in self.headers.values() or f"Bearer {KEY}" in self.headers.values(),
                       effort=body.get("output_config", {}).get("effort"), reasoning=body.get("reasoning_effort"),
                       tools=[t.get("name", t.get("function", {}).get("name")) for t in body.get("tools", [])],
                       markers=re.findall(r"marker-(cm-[a-z-]+)", text), carried=re.findall(r"fixture reply \d+", text),
                       notice="[charmer lineup notice" in text, result="tool_result" in text,
                       reply=f"fixture reply {len(server.rows) + 1}")
            status, payload = server.answer(body, row)
            server.rows.append(row)
            with server.log.open("a") as log:
                print(json.dumps(row), file=log)
        if row.get("held"):
            server.started.touch()
            end = time.monotonic() + 90
            while not server.release.exists() and time.monotonic() < end:
                time.sleep(0.05)
        sse = isinstance(payload, str)
        data = (payload if sse else json.dumps(payload)).encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/event-stream" if sse else "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class Server(http.server.ThreadingHTTPServer):
    def __init__(self, root, port=0, tls=False):
        super().__init__((HOST, port), Handler)
        self.url = f"{'https' if tls else 'http'}://{HOST}:{self.server_port}"
        self.log = root / f"requests-{self.server_port}.jsonl"
        self.started, self.release = self.log.with_suffix(".held"), self.log.with_suffix(".release")
        self.lock = threading.Lock()
        self.rows, self.models, self.roles = [], ["wire-b"], []
        self.reply = self.script = None
        if tls:
            self.cert, key = root / "fixture.crt", root / "fixture.key"
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                            "-subj", f"/CN={HOST}", "-addext", f"subjectAltName=IP:{HOST}",
                            "-keyout", key, "-out", self.cert], check=True, stderr=subprocess.DEVNULL)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(self.cert, key)
            self.socket = context.wrap_socket(self.socket, server_side=True)

    def __enter__(self):
        self.thread = threading.Thread(target=self.serve_forever, args=(0.02,))
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.release.touch()
        self.shutdown()
        self.thread.join()
        self.server_close()

    def answer(self, body, row):
        path = row["path"].partition("?")[0]
        if path.endswith("/models"):
            return 200, {"object": "list", "data": [{"id": m, "object": "model"} for m in self.models]}
        if path.endswith("/count_tokens"):
            return 200, {"input_tokens": 1}
        if self.reply:
            return self.reply
        if self.script and (reply := self.script(body, row)):
            return 200, reply
        if path.endswith("/chat/completions"):
            if row["stream"]:
                return 200, completion([{"content": row["reply"]}], "stop", body["model"])
            choice = {"message": {"role": "assistant", "content": row["reply"]}, "finish_reason": "stop", "index": 0}
            return 200, {"object": "chat.completion", "id": "c1", "model": body["model"], "choices": [choice]}
        if path.endswith("/messages"):
            if self.roles and "Agent" in row["tools"] and not row["markers"] and not row["result"]:
                roles, self.roles = self.roles, []
                row["reply"] = roles
                return 200, message(body, agents(roles), "tool_use")
            return 200, message(body, [{"type": "text", "text": row["reply"]}])
        return 404, {"error": "unexpected path"}
