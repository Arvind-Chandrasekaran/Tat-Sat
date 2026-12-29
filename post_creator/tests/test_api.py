import logging
import time
import uuid

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fakeredis import FakeAsyncRedis
from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.auth import TokenVerifier
from app.main import Dependencies, create_app
from app.rate_limit import RateLimiter
from app.service import PostService
from app.storage import UploadSigner

ISSUER = "https://project.supabase.co/auth/v1"
KEY = ec.generate_private_key(ec.SECP256R1())


class FakeBucket:
    """Stands in for Supabase Storage, the one thing that cannot run locally."""

    def __init__(self, failures=0):
        self.failures = failures

    async def create_signed_upload_url(self, path):
        if self.failures:
            self.failures -= 1
            raise OSError("storage down")
        return {"signed_url": f"https://storage.test/{path}?token=t", "token": "t"}


def build(sessions, redis=None, bucket=None, post_limit=100):
    return create_app(
        Dependencies(
            sessions=sessions,
            posts=PostService(sessions),
            verifier=TokenVerifier(ISSUER, lambda _t: KEY.public_key()),
            limiter=RateLimiter(redis or FakeAsyncRedis()),
            signer=UploadSigner(bucket or FakeBucket(), retry_delay=0),
            post_limit_per_minute=post_limit,
            upload_limit_per_minute=100,
        )
    )


def headers(user_id, key=None):
    token = jwt.encode(
        {"sub": str(user_id), "iss": ISSUER, "aud": "authenticated",
         "role": "authenticated", "exp": int(time.time()) + 60},
        KEY, algorithm="ES256",
    )
    return {"Authorization": f"Bearer {token}", "Idempotency-Key": str(key or uuid.uuid4())}


@pytest.fixture
def client(sessions):
    with TestClient(build(sessions)) as test_client:
        yield test_client


def error_code(response):
    return response.json()["error"]["code"]


def test_create_then_replay(client, make_user):
    auth = headers(make_user())
    first = client.post("/v1/posts", json={"text": "hi"}, headers=auth)
    second = client.post("/v1/posts", json={"text": "hi"}, headers=auth)

    assert (first.status_code, second.status_code) == (201, 200)
    assert first.json() == second.json()
    assert first.json()["text"] == "hi"


def test_requires_a_token(client):
    response = client.post("/v1/posts", json={"text": "hi"})
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert error_code(response) == "unauthenticated"


def test_requires_an_idempotency_key(client, make_user):
    auth = headers(make_user())
    del auth["Idempotency-Key"]
    response = client.post("/v1/posts", json={"text": "hi"}, headers=auth)
    assert response.status_code == 422


def test_validation_error_does_not_echo_the_input(client, make_user):
    response = client.post(
        "/v1/posts", json={"text": "secret" * 100}, headers=headers(make_user())
    )
    assert response.status_code == 422
    assert error_code(response) == "invalid_request"
    assert "secret" not in response.text


def test_business_rule_failures_have_stable_codes(client, make_user):
    response = client.post(
        "/v1/posts",
        json={"text": "hi", "parent_post_id": str(uuid.uuid4())},
        headers=headers(make_user()),
    )
    assert (response.status_code, error_code(response)) == (422, "parent_post_not_found")


def test_oversized_body_is_refused(client, make_user):
    response = client.post(
        "/v1/posts", content=b"x" * 300_000, headers=headers(make_user())
    )
    assert (response.status_code, error_code(response)) == (413, "payload_too_large")


def test_oversized_chunked_body_is_refused(client, make_user):
    chunks = (b"x" * 100_000 for _ in range(4))
    response = client.post("/v1/posts", content=chunks, headers=headers(make_user()))
    assert response.status_code == 413


def test_rate_limit_is_per_user(sessions, make_user):
    with TestClient(build(sessions, post_limit=2)) as client:
        busy, quiet = make_user(), make_user()
        codes = [
            client.post("/v1/posts", json={"text": "hi"}, headers=headers(busy)).status_code
            for _ in range(3)
        ]
        blocked = client.post("/v1/posts", json={"text": "hi"}, headers=headers(busy))
        other = client.post("/v1/posts", json={"text": "hi"}, headers=headers(quiet))

    assert codes == [201, 201, 429]
    assert int(blocked.headers["retry-after"]) >= 1
    assert other.status_code == 201


def test_redis_outage_does_not_stop_posting(sessions, make_user):
    class BrokenRedis(FakeAsyncRedis):
        def pipeline(self, *args, **kwargs):
            raise RedisConnectionError("down")

    with TestClient(build(sessions, redis=BrokenRedis())) as client:
        response = client.post("/v1/posts", json={"text": "hi"}, headers=headers(make_user()))
    assert response.status_code == 201


def test_database_outage_returns_503(database_url, make_user):
    dead = create_async_engine(
        database_url.update_query_dict({"host": "/nonexistent"}), poolclass=NullPool
    )
    with TestClient(build(async_sessionmaker(dead))) as client:
        response = client.post("/v1/posts", json={"text": "hi"}, headers=headers(uuid.uuid4()))
        ready = client.get("/health/ready")

    assert (response.status_code, error_code(response)) == (503, "dependency_unavailable")
    assert "retry-after" in response.headers
    assert ready.status_code == 503


def test_health(client):
    assert client.get("/health/live").status_code == 200
    assert client.get("/health/ready").status_code == 200


def test_upload_urls_are_scoped_to_the_user(client, make_user):
    user = make_user()
    response = client.post("/v1/media/upload-urls", json={"count": 2}, headers=headers(user))

    slots = response.json()["uploads"]
    assert response.status_code == 201 and len(slots) == 2
    assert all(s["path"] == f"{user}/{s['media_id']}" for s in slots)


def test_upload_urls_refused_for_inactive_user(client, make_user):
    response = client.post(
        "/v1/media/upload-urls", json={"count": 1}, headers=headers(make_user("deactivated"))
    )
    assert (response.status_code, error_code(response)) == (403, "author_not_active")


@pytest.mark.parametrize("count", [0, 5])
def test_upload_url_count_is_bounded(client, make_user, count):
    response = client.post(
        "/v1/media/upload-urls", json={"count": count}, headers=headers(make_user())
    )
    assert response.status_code == 422


def test_storage_signing_is_retried_then_reported(sessions, make_user):
    user = make_user()
    with TestClient(build(sessions, bucket=FakeBucket(failures=1))) as client:
        recovered = client.post("/v1/media/upload-urls", json={"count": 1}, headers=headers(user))
    with TestClient(build(sessions, bucket=FakeBucket(failures=10))) as client:
        failed = client.post("/v1/media/upload-urls", json={"count": 1}, headers=headers(user))

    assert recovered.status_code == 201
    assert (failed.status_code, error_code(failed)) == (503, "dependency_unavailable")


def test_logs_request_id_but_never_post_text(client, make_user, caplog):
    with caplog.at_level(logging.INFO):
        response = client.post(
            "/v1/posts",
            json={"text": "very private words"},
            headers=headers(make_user()) | {"X-Request-ID": "trace-123"},
        )
    assert response.headers["x-request-id"] == "trace-123"
    assert "post_created" in caplog.text
    assert "very private words" not in caplog.text


def test_untrusted_request_id_is_replaced(client):
    response = client.get("/health/live", headers={"X-Request-ID": "a b\"c" * 50})
    assert response.headers["x-request-id"] != "a b\"c" * 50
