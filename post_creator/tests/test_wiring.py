"""Starts the app exactly as production does, against local stand-ins for Supabase and Redis."""

import json
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fakeredis import TcpFakeServer
from fastapi.testclient import TestClient

from app.main import create_app

KEY = ec.generate_private_key(ec.SECP256R1())
SERVICE_KEY = "test-service-key"
signing_requests = []


class FakeSupabase(BaseHTTPRequestHandler):
    def do_GET(self):
        assert self.path == "/auth/v1/.well-known/jwks.json"
        jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(KEY.public_key()))
        self._reply({"keys": [jwk | {"kid": "k1", "use": "sig", "alg": "ES256"}]})

    def do_POST(self):
        signing_requests.append((self.path, self.headers["Authorization"]))
        self._reply({"url": self.path.removeprefix("/storage/v1") + "?token=signed"})

    def _reply(self, body):
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def serve(server):
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture
def production_app(monkeypatch, database_url):
    supabase = serve(ThreadingHTTPServer(("127.0.0.1", 0), FakeSupabase))
    redis = serve(TcpFakeServer(("127.0.0.1", 0)))
    base = f"http://127.0.0.1:{supabase.server_port}"
    monkeypatch.setenv("DATABASE_URL", database_url.render_as_string(hide_password=False))
    monkeypatch.setenv("SUPABASE_PROJECT_URL", base)
    monkeypatch.setenv("SUPABASE_SERVICE_KEY", SERVICE_KEY)
    monkeypatch.setenv("REDIS_URL", f"redis://127.0.0.1:{redis.server_address[1]}/0")
    monkeypatch.setenv("POST_LIMIT_PER_MINUTE", "2")
    with TestClient(create_app()) as client:
        yield client, base
    supabase.shutdown()
    redis.shutdown()


def test_full_flow(production_app, make_user, sql):
    client, base = production_app
    user = make_user()
    token = jwt.encode(
        {"sub": str(user), "iss": f"{base}/auth/v1", "aud": "authenticated",
         "role": "authenticated", "exp": int(time.time()) + 60},
        KEY, algorithm="ES256", headers={"kid": "k1"},
    )
    auth = {"Authorization": f"Bearer {token}"}

    slot = client.post("/v1/media/upload-urls", json={"count": 1}, headers=auth).json()["uploads"][0]
    assert signing_requests[-1] == (
        f"/storage/v1/object/upload/sign/post_media/{slot['path']}",
        f"Bearer {SERVICE_KEY}",
    )
    assert slot["token"] == "signed"

    # What the client's direct upload would leave behind in Supabase.
    sql("INSERT INTO storage.objects VALUES ('post_media', :n, '{\"mimetype\": \"image/png\"}')",
        n=slot["path"])

    codes = [
        client.post("/v1/posts", json={"text": "hi", "media_ids": [slot["media_id"]]},
                    headers=auth | {"Idempotency-Key": str(uuid.uuid4())}).status_code
        for _ in range(3)
    ]
    assert codes == [201, 201, 429]
    assert client.get("/health/ready").status_code == 200
