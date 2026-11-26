"""Serve the workbench and its single local assistant session."""

import json
import secrets
import threading
import webbrowser
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import JarvisError
from .assistant import Assistant


ASSET_DIR = Path(__file__).with_name("web")
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/workbench.css": ("workbench.css", "text/css; charset=utf-8"),
    "/workbench.js": ("workbench.js", "text/javascript; charset=utf-8"),
}


class Workbench(ThreadingHTTPServer):
    daemon_threads = False

    def __init__(self, assistant: Assistant, *, demo: bool, model_name: str):
        self.assistant = assistant
        self.demo = demo
        self.model_name = model_name
        self.session_key = secrets.token_urlsafe(24)
        self.lock = threading.Lock()
        super().__init__(("127.0.0.1", 0), _Handler)
        self.authority = f"127.0.0.1:{self.server_port}"
        self.origin = "http://" + self.authority

    @property
    def launch_url(self) -> str:
        return f"{self.origin}/#{self.session_key}"


class _Handler(BaseHTTPRequestHandler):
    server: Workbench

    def setup(self) -> None:
        super().setup()
        self.connection.settimeout(5)

    def log_message(self, format, *args) -> None:
        pass

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
            "base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, payload: dict) -> None:
        self._send(status, json.dumps(payload).encode("utf-8"), "application/json; charset=utf-8")

    def _authenticated(self) -> bool:
        expected = f"Bearer {self.server.session_key}".encode("ascii")
        received = self.headers.get("Authorization", "").encode("latin-1")
        return secrets.compare_digest(received, expected)

    def do_GET(self) -> None:
        if self.headers.get("Host") != self.server.authority:
            self._json(403, {"error": "Open the loopback address printed by Jarvis."})
        elif self.path in ASSETS:
            filename, content_type = ASSETS[self.path]
            self._send(200, (ASSET_DIR / filename).read_bytes(), content_type)
        elif self.path == "/api/session":
            if not self._authenticated():
                self._json(401, {"error": "Open the session link printed by Jarvis to connect."})
                return
            with self.server.lock:
                assistant = self.server.assistant
                pending = assistant.pending
                payload = {
                    "demo": self.server.demo,
                    "model": self.server.model_name,
                    "folders": sorted(assistant.folders),
                    "projects": sorted(assistant.servers.projects),
                    "pending": asdict(pending) if pending else None,
                }
            self._json(200, payload)
        else:
            self._json(404, {"error": "Page not found."})

    def do_POST(self) -> None:
        if self.headers.get("Host") != self.server.authority or self.headers.get("Origin") != self.server.origin:
            self._json(403, {"error": "Send requests from the local workbench."})
            return
        if not self._authenticated():
            self._json(401, {"error": "Open the session link printed by Jarvis to connect."})
            return
        if self.path not in ("/api/turn", "/api/approval"):
            self._json(404, {"error": "Action not found."})
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 16_384 or self.headers.get_content_type() != "application/json":
                raise ValueError
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError
        except (ValueError, UnicodeError, TimeoutError):
            self._json(400, {"error": "Send a JSON object under 16 KiB."})
            return

        try:
            with self.server.lock:
                assistant = self.server.assistant
                if self.path == "/api/turn":
                    message = data.get("message")
                    if not isinstance(message, str) or not message.strip() or len(message) > 2000:
                        raise ValueError("Enter a request between 1 and 2,000 characters.")
                    result = assistant.begin(message.strip())
                else:
                    approval_id, approved = data.get("approval_id"), data.get("approved")
                    if not isinstance(approval_id, str) or not isinstance(approved, bool):
                        raise ValueError("Send an approval ID and a yes or no decision.")
                    result = assistant.confirm(approval_id, approved)
        except ValueError as error:
            self._json(400, {"error": str(error)})
        except JarvisError as error:
            self._json(409, {"error": str(error)})
        else:
            self._json(200, asdict(result))


def run_workbench(assistant: Assistant, *, demo: bool, model_name: str) -> None:
    with Workbench(assistant, demo=demo, model_name=model_name) as server:
        print(f"Jarvis workbench\n{server.launch_url}\nPress Ctrl+C here to end the session.", flush=True)
        try:
            webbrowser.open(server.launch_url)
        except webbrowser.Error:
            pass
        server.serve_forever()
