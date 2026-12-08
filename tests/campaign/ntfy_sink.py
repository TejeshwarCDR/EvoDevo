"""A fake ntfy server for tests: records every POST (path, headers, body) and
answers with a configurable status after an optional delay. No real network.

``script`` is a list of answers used up first, one per request: a status, or
``(status, {header: value})`` (a 429 with Retry-After)."""
from __future__ import annotations

import http.server
import threading
import time


class NtfySink:
    def __init__(self, status: int = 200, delay: float = 0.0, script=()):
        self.script = list(script)
        self.status = status
        self.delay = delay
        self.requests = []
        self._lock = threading.Lock()
        sink = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0) or 0))
                with sink._lock:
                    sink.requests.append({"path": self.path, "headers": dict(self.headers),
                                          "body": body.decode("utf-8", "replace")})
                    answer = sink.script.pop(0) if sink.script else sink.status
                status, extra = answer if isinstance(answer, tuple) else (answer, {})
                if sink.delay:
                    time.sleep(sink.delay)
                try:
                    self.send_response(status)
                    for name, value in extra.items():
                        self.send_header(name, value)
                    self.end_headers()
                except OSError:
                    pass

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_port}"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()

    def titles(self):
        with self._lock:
            return [r["headers"].get("Title") for r in self.requests]

    def config_text(self, machine="mac", topic="evodevo-test", extra=""):
        return (f"machine_id: {machine}\nntfy:\n  server: {self.url}\n  topic: {topic}\n"
                f"timezone: Asia/Kolkata\n{extra}")
