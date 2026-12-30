"""A fake Open WebUI 0.14: knowledge bases, files and the chat, behind an API key."""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from email.parser import BytesParser
from email.policy import default
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import unquote, urlsplit

KEY = "sk-owui-ne-doit-jamais-sortir"


@dataclass
class Call:
    method: str
    path: str
    authorization: str | None
    body: Any


class FakeOpenWebUI:
    def __init__(self) -> None:
        self.key = KEY
        self.bases: dict[str, dict[str, Any]] = {
            "kb-alpha": {"name": "Alpha", "files": [], "write_access": True},
            "kb-perso": {"name": "Perso", "files": [], "write_access": True},
            "kb-lecture": {"name": "Partagée en lecture", "files": [], "write_access": False},
        }
        # id: {"name", "text"}
        self.files: dict[str, dict[str, str]] = {}
        self.calls: list[Call] = []
        self.chats: list[dict[str, Any]] = []
        self.models = ["alpha-assistant", "llama3"]
        # Close every connection without an answer, as an unreachable server would.
        self.down = False
        self.status: int | None = None  # answer every call with it
        self.pending_polls = 1
        self.sources: list[dict[str, Any]] = []
        self.answer = "Le devis part vendredi [L2]."
        self._polls: dict[str, int] = {}
        self._next = 0
        self.lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args: Any) -> None:
                pass

            def do_GET(self) -> None:
                outer.handle(self)

            do_POST = do_DELETE = do_GET

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, args=(0.02,), daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.httpd.server_port}"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    def documents(self, base: str) -> list[str]:
        """Texts of the files of a base."""
        return [self.files[file_id]["text"] for file_id in self.bases[base]["files"]]

    # ------------------------------------------------------------------
    def handle(self, request: BaseHTTPRequestHandler) -> None:
        length = int(request.headers.get("content-length") or 0)
        raw = request.rfile.read(length) if length else b""
        if self.down:
            request.close_connection = True
            return
        content_type = request.headers.get("content-type", "")
        body: Any = None
        if content_type.startswith("multipart/"):
            message = BytesParser(policy=default).parsebytes(
                f"Content-Type: {content_type}\r\n\r\n".encode() + raw
            )
            body = {
                part.get_param("name", header="content-disposition"): (
                    part.get_filename(),
                    part.get_payload(decode=True).decode(),
                )
                for part in message.iter_parts()
            }
        elif raw:
            body = json.loads(raw)
        path = urlsplit(request.path).path
        call = Call(request.command, request.path, request.headers.get("authorization"), body)
        self.calls.append(call)
        try:
            with self.lock:
                self._answer(request, call, path)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, request: BaseHTTPRequestHandler, data: Any, status: int = 200) -> None:
        payload = json.dumps(data).encode()
        request.send_response(status)
        request.send_header("content-type", "application/json")
        request.send_header("content-length", str(len(payload)))
        request.end_headers()
        request.wfile.write(payload)

    def _answer(self, request: BaseHTTPRequestHandler, call: Call, path: str) -> None:
        if self.status:
            return self._json(request, {"detail": "en panne"}, self.status)
        if call.authorization != f"Bearer {self.key}":
            return self._json(request, {"detail": "Not authenticated"}, 401)
        parts = [unquote(part) for part in path.strip("/").split("/")]
        method = call.method
        if path == "/api/models":
            return self._json(request, {"data": [{"id": name} for name in self.models]})
        if path == "/api/chat/completions":
            return self._chat(request, call.body)
        if parts[:3] != ["api", "v1", "knowledge"] and parts[:3] != ["api", "v1", "files"]:
            return self._json(request, {"detail": "Not Found"}, 404)
        rest = parts[3:]
        if parts[2] == "knowledge":
            if method == "GET" and not rest:
                page = int((urlsplit(request.path).query or "page=1").split("=")[1])
                items = [
                    {"id": key, "name": base["name"], "write_access": base["write_access"]}
                    for key, base in self.bases.items()
                ]
                return self._json(
                    request, {"items": items if page == 1 else [], "total": len(items)}
                )
            if method == "POST" and rest == ["create"]:
                key = f"kb-{len(self.bases)}"
                self.bases[key] = {"name": call.body["name"], "files": [], "write_access": True}
                return self._json(request, {"id": key, "name": call.body["name"]})
            if method == "POST" and len(rest) == 3 and rest[1:] == ["file", "add"]:
                base = self.bases.get(rest[0])
                file_id = call.body["file_id"]
                if base is None or file_id not in self.files:
                    return self._json(request, {"detail": "Not found"}, 400)
                base["files"].append(file_id)
                return self._json(request, {"id": rest[0], "files": [{"id": file_id}]})
        else:
            if method == "POST" and not rest:
                self._next += 1
                file_id = f"file-{self._next}"
                name, text = call.body["file"]
                self.files[file_id] = {"name": name, "text": text}
                return self._json(request, {"status": True, "id": file_id, "filename": name})
            if method == "GET" and len(rest) == 3 and rest[1:] == ["process", "status"]:
                if rest[0] not in self.files:
                    return self._json(request, {"detail": "Not found"}, 404)
                seen = self._polls[rest[0]] = self._polls.get(rest[0], 0) + 1
                status = "pending" if seen <= self.pending_polls else "completed"
                return self._json(request, {"status": status, "error": None})
            if method == "DELETE" and len(rest) == 1:
                if self.files.pop(rest[0], None) is None:
                    return self._json(request, {"detail": "Not found"}, 404)
                for base in self.bases.values():
                    base["files"] = [item for item in base["files"] if item != rest[0]]
                return self._json(request, {"message": "File deleted successfully"})
        return self._json(request, {"detail": "Not Found"}, 404)

    def _chat(self, request: BaseHTTPRequestHandler, body: dict[str, Any]) -> None:
        self.chats.append(body)
        request.send_response(200)
        request.send_header("content-type", "text/event-stream")
        request.end_headers()
        events: list[dict[str, Any]] = []
        if self.sources:
            events.append({"sources": self.sources})
        events.append({"choices": [{"delta": {"content": self.answer}, "finish_reason": None}]})
        events.append({"choices": [{"delta": {}, "finish_reason": "stop"}]})
        for event in events:
            request.wfile.write(b"data: " + json.dumps(event).encode() + b"\n\n")
        request.wfile.write(b"data: [DONE]\n\n")
        request.wfile.flush()
