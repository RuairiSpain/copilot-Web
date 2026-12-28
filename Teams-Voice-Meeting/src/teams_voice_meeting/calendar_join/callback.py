"""Receiver for Graph call notifications (the public endpoint of calendar mode).

Informational only. Notifications are not authenticated in this MVP, so nothing here changes what the
scheduler does; it only logs and records the last state of each call.
"""

from __future__ import annotations

import json
import logging
import threading
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

log = logging.getLogger(__name__)
MAX_BODY = 1_000_000


class CallRegistry:
    """Last known state per call. Bounded and thread-safe: the receiver is public and unauthenticated."""

    MAX_ENTRIES = 1000
    MAX_ID = 128
    MAX_STATE = 32

    def __init__(self) -> None:
        self.states: OrderedDict[str, str] = OrderedDict()
        self._lock = threading.Lock()

    def update(self, payload: object) -> None:
        """Raises ValueError for a payload that is not a Graph notification collection."""
        if not isinstance(payload, dict) or not isinstance(payload.get("value", []), list):
            raise ValueError("expected an object with a value list")
        for n in payload.get("value", []):
            if not isinstance(n, dict):
                raise ValueError("notification must be an object")
            data = n.get("resourceData")
            state = (data.get("state") if isinstance(data, dict) else None) or n.get("changeType")
            url = n.get("resourceUrl")
            if not isinstance(url, str) or not isinstance(state, str):
                continue
            call_id = url.rstrip("/").rsplit("/", 1)[-1][: self.MAX_ID]
            if call_id:
                with self._lock:
                    self.states[call_id] = state[: self.MAX_STATE]
                    self.states.move_to_end(call_id)
                    while len(self.states) > self.MAX_ENTRIES:
                        self.states.popitem(last=False)
                log.info("call %s: %s", call_id, state[: self.MAX_STATE])


def make_server(host: str, port: int, registry: CallRegistry) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        timeout = 10  # seconds; closes clients that stall before or during a request

        def _reply(self, code: int, body: bytes = b"{}") -> None:
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self._reply(200 if self.path == "/healthz" else 404)

        def do_POST(self):
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return self._reply(400)
            if length < 0:
                return self._reply(400)
            if length > MAX_BODY:
                return self._reply(413)
            try:
                registry.update(json.loads(self.rfile.read(length) or b"{}"))
            except (ValueError, UnicodeDecodeError):
                return self._reply(400)
            self._reply(202)

        def log_message(self, *args):  # keep request lines out of stderr
            pass

    return ThreadingHTTPServer((host, port), Handler)


def serve_in_background(listen: str, registry: CallRegistry) -> ThreadingHTTPServer:
    host, _, port = listen.rpartition(":")
    server = make_server(host or "0.0.0.0", int(port), registry)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
