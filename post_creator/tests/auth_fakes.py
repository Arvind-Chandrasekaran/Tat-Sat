"""A local stand-in for Supabase Auth: signing keys, tokens and the JWKS endpoint."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import UUID

import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from jwt.algorithms import ECAlgorithm

ISSUER = "https://example.supabase.co/auth/v1"


class SigningKey:
    def __init__(self, key_id: str) -> None:
        self.key_id = key_id
        self.private = ec.generate_private_key(ec.SECP256R1())

    def public_jwk(self) -> dict:
        jwk = ECAlgorithm.to_jwk(self.private.public_key(), as_dict=True)
        return jwk | {"kid": self.key_id, "use": "sig", "alg": "ES256"}

    def token(self, user_id: UUID | str, *, key_id: str | None = None, **claims) -> str:
        """A valid token, with claims replaced by keyword, or removed with None."""
        payload = {
            "sub": str(user_id),
            "iss": ISSUER,
            "aud": "authenticated",
            "exp": int(time.time()) + 300,
        } | claims
        payload = {name: value for name, value in payload.items() if value is not None}
        headers = {"kid": key_id or self.key_id}
        return jwt.encode(payload, self.private, algorithm="ES256", headers=headers)


class JwksServer:
    def __init__(self, *keys: SigningKey) -> None:
        self.keys = list(keys)
        self.status = 200
        self.body: bytes | None = None
        self.delay = 0.0
        self.fetches = 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                outer.fetches += 1
                time.sleep(outer.delay)
                body = outer.body
                if body is None:
                    jwks = {"keys": [key.public_jwk() for key in outer.keys]}
                    body = json.dumps(jwks).encode()
                self.send_response(outer.status)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args: object) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_port}/jwks.json"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
