import time
import uuid

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec

from app import errors
from app.auth import TokenVerifier

ISSUER = "https://project.supabase.co/auth/v1"
KEY = ec.generate_private_key(ec.SECP256R1())


def token(key=KEY, algorithm="ES256", **overrides):
    claims = {
        "sub": str(uuid.uuid4()), "iss": ISSUER, "aud": "authenticated",
        "role": "authenticated", "exp": int(time.time()) + 60,
    } | overrides
    return jwt.encode({k: v for k, v in claims.items() if v is not None}, key, algorithm=algorithm)


def verify(value, resolve=lambda _token: KEY.public_key()):
    return TokenVerifier(ISSUER, resolve).verify(value)


def test_returns_the_user_id(run_async):
    user = uuid.uuid4()
    assert run_async(verify(token(sub=str(user)))) == user


@pytest.mark.parametrize(
    "bad",
    [
        "garbage",
        token(exp=int(time.time()) - 60),
        token(exp=None),
        token(aud="other"),
        token(iss="https://evil.example/auth/v1"),
        token(sub=None),
        token(sub="not-a-uuid"),
        token(role="anon"),
        token(role="service_role"),
        token(is_anonymous=True),
        token(key=ec.generate_private_key(ec.SECP256R1())),
        token(key="a" * 32, algorithm="HS256"),
    ],
)
def test_rejects_bad_tokens(run_async, bad):
    with pytest.raises(errors.Unauthenticated):
        run_async(verify(bad))


def test_key_server_outage_is_not_reported_as_a_bad_token(run_async):
    def down(_token):
        raise jwt.PyJWKClientConnectionError("down")

    with pytest.raises(errors.DependencyUnavailable):
        run_async(verify(token(), down))
