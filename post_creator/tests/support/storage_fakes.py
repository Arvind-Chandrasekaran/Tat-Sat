"""A local stand-in for Supabase Storage's signed upload URL and object info endpoints."""

import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SIGN_PREFIX = "/storage/v1/object/upload/sign/"
INFO_PREFIX = "/storage/v1/object/info/"
TOKEN = "s3cret-upload-token"


def error_reply(status: str, code: str, error: str, message: str) -> bytes:
    """Storage's error format. It answers most errors with HTTP 400 and this body."""
    return json.dumps(
        {"statusCode": status, "code": code, "error": error, "message": message}
    ).encode()


NOT_FOUND = error_reply("404", "NoSuchKey", "not_found", "Object not found")
BUCKET_NOT_FOUND = error_reply(
    "404", "NoSuchBucket", "Bucket not found", "Bucket not found"
)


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
        # Stored files, as "bucket/path" to content type.
        self.files: dict[str, str] = {}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                path = self.path.removeprefix("/storage/v1")
                signed = json.dumps({"url": f"{path}?token={TOKEN}"}).encode()
                self._reply(200, signed)

            def do_GET(self) -> None:
                name = self.path.removeprefix(INFO_PREFIX)
                if name not in outer.files:
                    self._reply(400, NOT_FOUND)
                    return
                bucket, _, path = name.partition("/")
                info = {
                    "id": "0b8c5f0e-1d0a-4a57-9a53-6f3f3b1a2c11",
                    "name": path,
                    "version": "5a1f7a52-1f0e-4f5b-9b6a-0d9d9b1f0c3e",
                    "bucket_id": bucket,
                    "size": 1024,
                    "content_type": outer.files[name],
                    "cache_control": "max-age=3600",
                    "etag": '"d41d8cd98f00b204e9800998ecf8427e"',
                    "metadata": {},
                    "last_modified": "2026-12-31T00:00:00.000Z",
                    "created_at": "2026-12-31T00:00:00.000Z",
                }
                self._reply(200, json.dumps(info).encode())

            def _reply(self, status: int, body: bytes) -> None:
                """Send this, unless the test has set a status or body instead."""
                outer.requests.append(Received(self.path, self.headers))
                outer.on_request()
                time.sleep(outer.delay)
                if outer.body is not None:
                    status, body = outer.status, outer.body
                elif outer.status != 200:
                    status = outer.status
                try:
                    self.send_response(status)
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
