"""Verifies Supabase access tokens locally against the project's public signing keys."""

import asyncio
from collections.abc import Callable
from typing import Any
from uuid import UUID

import jwt

from app import errors

# Asymmetric only. Allowing HS256 would let a public key be used as a signing secret.
ALGORITHMS = ["ES256", "RS256"]


class TokenVerifier:
    def __init__(self, issuer: str, signing_key: Callable[[str], Any]):
        self._issuer = issuer
        self._signing_key = signing_key

    async def verify(self, token: str) -> UUID:
        try:
            # Fetching keys does blocking network IO when the cache is cold.
            key = await asyncio.to_thread(self._signing_key, token)
            claims = jwt.decode(
                token,
                key,
                algorithms=ALGORITHMS,
                audience="authenticated",
                issuer=self._issuer,
                leeway=10,
                options={"require": ["exp", "sub", "aud", "iss"]},
            )
            if claims.get("role") != "authenticated" or claims.get("is_anonymous"):
                raise errors.Unauthenticated
            return UUID(str(claims["sub"]))
        except (jwt.PyJWKClientConnectionError, jwt.PyJWKSetError) as exc:
            raise errors.DependencyUnavailable from exc
        except (jwt.PyJWTError, ValueError) as exc:
            raise errors.Unauthenticated from exc


def supabase_signing_key(jwks_url: str) -> Callable[[str], Any]:
    client = jwt.PyJWKClient(jwks_url, timeout=5, lifespan=600)
    return lambda token: client.get_signing_key_from_jwt(token).key
