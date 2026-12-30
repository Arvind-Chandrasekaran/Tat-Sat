"""A local stand-in for Supabase Storage's signed upload URL endpoint."""

import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SIGN_PREFIX = "/storage/v1/object/upload/sign/"
TOKEN = "s3cret-upload-token"


@dataclass
class Received:
    path: str
    headers: Message


class StorageServer:
    def __init__(self) -> None:
        self.status = 200
        self.body: bytes | None = None
        self.delay = 0.0
        self.requests: list[Received] = []
        self.on_request: Callable[[], None] = lambda: None
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                outer.requests.append(Received(self.path, self.headers))
                outer.on_request()
                time.sleep(outer.delay)
                body = outer.body
                if body is None:
                    path = self.path.removeprefix("/storage/v1")
                    body = json.dumps({"url": f"{path}?token={TOKEN}"}).encode()
                try:
                    self.send_response(outer.status)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass  # The caller timed out.

            def log_message(self, *args: object) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_port}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
