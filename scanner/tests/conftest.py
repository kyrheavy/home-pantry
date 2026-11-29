import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


class FakeServer:
    """A local HTTP server. replies maps "METHOD /path" to (status, text)."""

    def __init__(self):
        self.calls, self.headers = [], {}
        self.replies, self.hanging = {}, set()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self._serve()

            def do_POST(self):
                self._serve()

            def _serve(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                key = f"{self.command} {self.path}"
                fake.calls.append((key, json.loads(body) if body else None))
                fake.headers = dict(self.headers.items())
                if key in fake.hanging:
                    time.sleep(0.5)
                    return
                status, raw = fake.replies.get(key, (404, "{}"))
                try:
                    self.send_response(status)
                    self.end_headers()
                    self.wfile.write(raw.encode())
                except OSError:
                    pass

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()

    def reply(self, key, body, status=200):
        self.replies[key] = (status, body if isinstance(body, str) else json.dumps(body))


@pytest.fixture
def http():
    server = FakeServer()
    yield server
    server.server.shutdown()
    server.server.server_close()
