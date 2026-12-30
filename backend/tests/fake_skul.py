"""A fake obsidian-mcp: MCP over streamable HTTP behind a bearer token, with the verbs that
Transcribe uses and their rules (server/app.py, verbs.py, updater.py of obsidian-mcp)."""

from __future__ import annotations

import json
import re
import threading
import uuid
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

TOKEN = "skul-jeton-ne-doit-jamais-sortir"
INDEX = "wiki/projects/alpha/🏢 Alpha - Index.md"
SECTION = re.compile(r"^## (.+)$", re.MULTILINE)
LINK = re.compile(r"\[\[([^\]|#]+)")


@dataclass
class Call:
    tool: str
    arguments: dict[str, Any]
    authorization: str | None


class FakeSkul:
    def __init__(self) -> None:
        # path: {"frontmatter", "body", "revision"}
        self.pages: dict[str, dict[str, Any]] = {
            INDEX: {"frontmatter": {"type": "project"}, "body": "# Alpha\n", "revision": "r0"}
        }
        self.calls: list[Call] = []
        self.sessions: set[str] = set()
        self.closed: list[str] = []
        self.down = False
        self.status: int | None = None
        self.lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args: Any) -> None:
                pass

            def do_POST(self) -> None:
                outer.handle(self)

            do_DELETE = do_GET = do_POST

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, args=(0.02,), daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.httpd.server_port}/mcp"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    def notes(self) -> dict[str, dict[str, Any]]:
        return {path: page for path, page in self.pages.items() if path.startswith("wiki/sources/")}

    def writes(self) -> list[Call]:
        return [call for call in self.calls if call.tool in {"vault_ingest", "vault_update"}]

    # ------------------------------------------------------------------
    def _send(self, request: BaseHTTPRequestHandler, status: int, data: Any = None,
              headers: dict[str, str] | None = None, sse: bool = False) -> None:
        if data is None:
            payload, kind = b"", "application/json"
        elif sse:
            payload = f"event: message\ndata: {json.dumps(data)}\n\n".encode()
            kind = "text/event-stream"
        else:
            payload, kind = json.dumps(data).encode(), "application/json"
        request.send_response(status)
        request.send_header("Content-Type", kind)
        request.send_header("Content-Length", str(len(payload)))
        for name, value in (headers or {}).items():
            request.send_header(name, value)
        request.end_headers()
        request.wfile.write(payload)

    def handle(self, request: BaseHTTPRequestHandler) -> None:
        length = int(request.headers.get("content-length") or 0)
        raw = request.rfile.read(length) if length else b""
        if self.down:
            request.close_connection = True
            return
        if self.status:
            return self._send(request, self.status, {"error": "occupé"})
        if request.path != "/mcp":
            return self._send(request, 404, {"detail": "Not Found"})
        if request.headers.get("authorization") != f"Bearer {TOKEN}":
            return self._send(request, 401, {"error": "non autorise"})
        session = request.headers.get("mcp-session-id")
        if request.command == "DELETE":
            self.closed.append(session or "")
            return self._send(request, 200)
        message = json.loads(raw)
        if message.get("method") == "initialize":
            session = uuid.uuid4().hex
            self.sessions.add(session)
            result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                      "serverInfo": {"name": "obsidian-vault", "version": "2.1.1"}}
            return self._send(request, 200, {"jsonrpc": "2.0", "id": message["id"],
                                             "result": result},
                              {"mcp-session-id": session}, sse=True)
        if session not in self.sessions:
            return self._send(request, 400, {"error": "session manquante"})
        if "id" not in message:
            return self._send(request, 202)
        assert request.headers.get("mcp-protocol-version") == "2025-06-18"
        params = message["params"]
        call = Call(params["name"], params["arguments"], request.headers.get("authorization"))
        with self.lock:
            self.calls.append(call)
            value = self.tool(call.tool, call.arguments)
        result = {"content": [{"type": "text", "text": json.dumps(value)}],
                  "structuredContent": {"result": value}, "isError": False}
        self._send(request, 200, {"jsonrpc": "2.0", "id": message["id"], "result": result},
                   sse=True)

    # ------------------------------------------------------------------
    def _revise(self, path: str) -> str:
        page = self.pages[path]
        page["revision"] = uuid.uuid4().hex[:8]
        return page["revision"]

    def _broken(self, body: str) -> list[str]:
        known = {path.rsplit("/", 1)[-1].removesuffix(".md") for path in self.pages}
        return [name for name in LINK.findall(body) if name not in known]

    def tool(self, name: str, args: dict[str, Any]) -> Any:
        if name == "vault_rules":
            return [{"regle": "raw-immuable"}, {"regle": "gabarit-statut"}]
        if name == "vault_get":
            path = args["reference"]
            if path not in self.pages:
                # obsidian-mcp falls back on a search: another note, or a refusal.
                others = sorted(self.pages)
                if not others:
                    return {"refus": f"introuvable : {path}"}
                path = others[0]
            page = self.pages[path]
            return {"chemin": path, "revision": page["revision"],
                    "frontmatter": page["frontmatter"], "contenu": page["body"]}
        if name == "vault_ingest":
            for path, page in self.pages.items():
                if page["frontmatter"].get("source_url") == args["source_url"]:
                    return {"existe": True, "chemin": path, "revision": page["revision"],
                            "sections": SECTION.findall(page["body"]),
                            "suggestion": f"vault_update sur {path} — source deja ingeree"}
            path = f"wiki/sources/{args['domaine']}/{args['titre']}.md"
            if path in self.pages:
                return {"refus": f"{path} existe deja : utiliser appliquer pour la modifier."}
            # creer_liens=True: a link to nothing makes an empty page.
            for missing in self._broken(args["contenu"]):
                self.pages[f"wiki/concepts/{missing}.md"] = {
                    "frontmatter": {"status": "draft"}, "body": "", "revision": "e"}
            self.pages[path] = {
                "frontmatter": {"type": "source", "domain": args["domaine"],
                                "source_url": args["source_url"],
                                "author": args["auteur_source"], "date_added": "2026-12-25"},
                "body": args["contenu"], "revision": ""}
            return {"chemin": path, "revision": self._revise(path), "octets": 1,
                    "commit": True, "avertissements": []}
        if name == "vault_update":
            path = args["chemin"]
            if path not in self.pages:
                return {"refus": f"{path} n'existe pas"}
            page = self.pages[path]
            if page["revision"] != args["revision_lue"]:
                return {"refus": f"{path} a change depuis la lecture. Relire la page (vault_get) "
                                 "et rejouer l'operation avec la revision rendue."}
            body, frontmatter = page["body"], dict(page["frontmatter"])
            for op in args["operations"]:
                if op["op"] == "definir_frontmatter":
                    frontmatter.update(op["champs"])
                    continue
                titre, contenu = op["titre"], op["contenu"]
                found = re.search(rf"^## {re.escape(titre)}$", body, re.MULTILINE)
                if op["op"] == "ajouter_section":
                    if found:
                        return {"refus": f"la section '{titre}' existe deja"}
                    body = body.rstrip("\n") + f"\n\n## {titre}\n\n{contenu}"
                elif op["op"] == "remplacer_section":
                    if not found:
                        return {"refus": f"section '{titre}' introuvable"}
                    following = SECTION.search(body, found.end())
                    end = following.start() if following else len(body)
                    body = body[: found.end() + 1] + contenu + "\n" + body[end:]
                else:
                    return {"refus": f"op inconnue ({op['op']!r})"}
            if frontmatter.get("status") not in {None, "draft", "refined", "archived"}:
                return {"refus": "status hors liste"}
            if self._broken(body) and not args.get("creer_liens"):
                return {"refus": "lien casse"}
            page["body"], page["frontmatter"] = body, frontmatter
            return {"chemin": path, "revision": self._revise(path)}
        return {"refus": f"outil inconnu {name}"}
