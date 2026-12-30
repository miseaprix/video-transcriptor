"""A scriptable model server speaking the Ollama and OpenAI protocols."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


@dataclass
class Reply:
    text: str = ""
    status: int = 200
    cut: bool = False  # close the connection before the end
    delay: float = 0.0  # silence before the first token
    pace: float = 0.0  # silence between tokens
    reason: str = "stop"
    error: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    prompt_tokens: int = 100


@dataclass
class Call:
    method: str
    path: str
    headers: dict[str, str]
    body: dict[str, Any]

    @property
    def prompt(self) -> str:
        return "\n".join(message["content"] for message in self.body.get("messages", []))


class FakeModelServer:
    def __init__(self) -> None:
        self.calls: list[Call] = []
        self.reply: Callable[[Call], Reply] = lambda _call: Reply("ok")
        self.models = ["petit:latest", "grand:12b"]
        self.max_context = 131_072
        self.parameters = "num_ctx 16384\ntemperature 1"
        # Differences of a model: fields of /api/show, or of the OpenAI list.
        self.details: dict[str, dict[str, Any]] = {}
        self.has_list = True
        self.required_key: str | None = None
        self.redirect_to: str | None = None
        self.is_ollama = True
        self.running = 0
        self.max_running = 0
        self.lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args: Any) -> None:
                pass

            def do_GET(self) -> None:
                outer.handle(self)

            do_POST = do_GET

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, args=(0.02,), daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.httpd.server_port}"

    @property
    def generations(self) -> list[Call]:
        return [call for call in self.calls if call.path.endswith(("/api/chat", "/completions"))]

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    def handle(self, request: BaseHTTPRequestHandler) -> None:
        length = int(request.headers.get("content-length") or 0)
        raw = request.rfile.read(length) if length else b"{}"
        call = Call(
            request.command,
            request.path,
            {key.lower(): value for key, value in request.headers.items()},
            json.loads(raw),
        )
        self.calls.append(call)
        try:
            self._answer(request, call)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, request: BaseHTTPRequestHandler, data: Any, status: int = 200) -> None:
        body = json.dumps(data).encode()
        request.send_response(status)
        request.send_header("content-type", "application/json")
        request.send_header("content-length", str(len(body)))
        request.end_headers()
        request.wfile.write(body)

    def _answer(self, request: BaseHTTPRequestHandler, call: Call) -> None:
        if self.redirect_to:
            request.send_response(302)
            request.send_header("location", self.redirect_to)
            request.send_header("content-length", "0")
            request.end_headers()
            return
        if self.is_ollama and call.path == "/api/version":
            return self._json(request, {"version": "0.40.24"})
        if self.required_key and call.headers.get("authorization") != f"Bearer {self.required_key}":
            return self._json(request, {"error": "unauthorized"}, 401)
        if call.path == "/api/tags":
            return self._json(request, {"models": [{"name": name} for name in self.models]})
        if call.path == "/v1/models":
            if not self.has_list:
                return self._json(request, {"error": "not found"}, 404)
            return self._json(
                request,
                {"data": [{"id": name, **self.details.get(name, {})} for name in self.models]},
            )
        if call.path == "/api/show":
            return self._json(
                request,
                {
                    "parameters": self.parameters,
                    "model_info": {"faux.context_length": self.max_context},
                    "capabilities": ["completion"],
                    "details": {"family": "faux"},
                    **self.details.get(call.body["model"], {}),
                },
            )
        if call.path == "/api/generate":
            return self._json(request, {"done": True})
        if call.path not in {"/api/chat", "/v1/chat/completions"}:
            return self._json(request, {"error": "not found"}, 404)
        with self.lock:
            self.running += 1
            self.max_running = max(self.max_running, self.running)
        try:
            self._generate(request, call, self.reply(call))
        finally:
            with self.lock:
                self.running -= 1

    def _generate(self, request: BaseHTTPRequestHandler, call: Call, reply: Reply) -> None:
        if reply.status != 200:
            return self._json(request, {"error": reply.error or "refusé"}, reply.status)
        ollama = call.path == "/api/chat"
        request.send_response(200)
        for name, value in reply.headers.items():
            request.send_header(name, value)
        request.end_headers()
        time.sleep(reply.delay)
        pieces = [reply.text[index : index + 12] for index in range(0, len(reply.text), 12)]
        for piece in pieces:
            event: dict[str, Any]
            if ollama:
                event = {"message": {"role": "assistant", "content": piece}, "done": False}
            else:
                event = {"choices": [{"delta": {"content": piece}, "finish_reason": None}]}
            self._event(request, event, ollama)
            time.sleep(reply.pace)
        if reply.cut:
            return
        if reply.error:
            return self._event(request, {"error": reply.error}, ollama)
        if ollama:
            self._event(
                request,
                {
                    "message": {"role": "assistant", "content": ""},
                    "done": True,
                    "done_reason": reply.reason,
                    "prompt_eval_count": reply.prompt_tokens,
                    "eval_count": len(pieces),
                },
                True,
            )
        else:
            self._event(
                request, {"choices": [{"delta": {}, "finish_reason": reply.reason}]}, False
            )
            self._event(
                request, {"choices": [], "usage": {"prompt_tokens": reply.prompt_tokens}}, False
            )
            request.wfile.write(b"data: [DONE]\n\n")

    @staticmethod
    def _event(request: BaseHTTPRequestHandler, event: dict[str, Any], ollama: bool) -> None:
        line = json.dumps(event).encode()
        request.wfile.write(line + b"\n" if ollama else b"data: " + line + b"\n\n")
        request.wfile.flush()
