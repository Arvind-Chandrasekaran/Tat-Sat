import base64
import hashlib
import hmac
import json
import logging
import time
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Annotated

import jwt
import psycopg
import pytest
from cryptography.hazmat.primitives import serialization
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.clients import database as app_database
from app.clients.database import get_session
from app.core.config import Settings
from app.main import create_app
from app.security import signing_keys
from app.security.auth import CurrentUserId, auth_url, jwks_url
from app.security.signing_keys import SigningKeys
from tests.conftest import VALID_ENV
from tests.support.auth_fakes import ISSUER, JwksServer, SigningKey
from tests.support.database import LocalDatabase

Session = Annotated[AsyncSession, Depends(get_session)]


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr(signing_keys, "monotonic", clock)
    return clock


def pool(client: TestClient):
    return client.app.state.sessions.kw["bind"].pool


def build_client(database_url: str, jwks: JwksServer) -> TestClient:
    values = {name.lower(): value for name, value in VALID_ENV.items()}
    settings = Settings(**values | {"database_url": database_url})
    app = create_app(settings)

    @app.get("/me")
    async def me(user_id: CurrentUserId, session: Session) -> dict[str, str]:
        # The auth lookup must not still be holding a connection here.
        assert not session.in_transaction()
        return {"user_id": str(user_id)}

    @app.get("/checked-out")
    async def checked_out(user_id: CurrentUserId) -> int:
        return app.state.sessions.kw["bind"].pool.checkedout()

    @app.get("/db-role")
    async def db_role(user_id: CurrentUserId, session: Session) -> str:
        async with session.begin():
            return await session.scalar(text("SELECT current_user"))

    @app.get("/bad-sql")
    async def bad_sql(user_id: CurrentUserId, session: Session) -> None:
        async with session.begin():
            await session.execute(text("SELECT * FROM domain.no_such_table"))

    @app.get("/forbidden-sql")
    async def forbidden_sql(user_id: CurrentUserId, session: Session) -> None:
        async with session.begin():
            await session.execute(text("DELETE FROM domain.users"))

    @app.get("/slow-sql")
    async def slow_sql(session: Session) -> None:
        async with session.begin():
            await session.execute(text("SELECT pg_sleep(30)"))

    @app.get("/holds-connection")
    async def holds_connection(session: Session) -> None:
        # No transaction block: only closing the session releases the connection.
        await session.execute(text("SELECT 1"))
        raise RuntimeError("boom")

    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def client(database: LocalDatabase, jwks: JwksServer) -> Iterator[TestClient]:
    with build_client(database.service_url, jwks) as client:
        client.app.state.signing_keys = SigningKeys(jwks.url)
        yield client


@pytest.fixture
def user(make_user: Callable[..., uuid.UUID]) -> uuid.UUID:
    return make_user()


def get(client: TestClient, token: str, path: str = "/me"):
    return client.get(path, headers={"Authorization": f"Bearer {token}"})


def assert_error(response, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == code
    if status == 401:
        assert response.headers["WWW-Authenticate"] == "Bearer"


def segment(data: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()


@pytest.mark.parametrize("url", ["https://a.supabase.co", "https://a.supabase.co/"])
def test_urls_do_not_double_slashes(url: str) -> None:
    assert auth_url(url) == "https://a.supabase.co/auth/v1"
    assert jwks_url(url) == "https://a.supabase.co/auth/v1/.well-known/jwks.json"


def test_app_reads_keys_from_the_project(database: LocalDatabase, jwks: JwksServer) -> None:
    with build_client(database.service_url, jwks) as client:
        url = client.app.state.signing_keys._client.uri

    assert url == f"{ISSUER}/.well-known/jwks.json"


def test_active_user(client: TestClient, signing_key: SigningKey, user: uuid.UUID) -> None:
    response = get(client, signing_key.token(user))

    assert response.status_code == 200, response.text
    assert response.json() == {"user_id": str(user)}
    assert pool(client).checkedout() == 0


def test_auth_releases_its_connection_before_the_endpoint(
    client: TestClient, signing_key: SigningKey, user: uuid.UUID
) -> None:
    assert get(client, signing_key.token(user), "/checked-out").json() == 0


def test_service_connects_as_the_restricted_role(
    client: TestClient, signing_key: SigningKey, user: uuid.UUID
) -> None:
    assert get(client, signing_key.token(user), "/db-role").json() == "post_creator"


@pytest.mark.parametrize(
    "header", [None, "", "Bearer", "Bearer ", "Basic abc", "abc.def.ghi"]
)
def test_missing_or_malformed_header(
    client: TestClient, jwks: JwksServer, header: str | None
) -> None:
    headers = {} if header is None else {"Authorization": header}

    assert_error(client.get("/me", headers=headers), 401, "missing_token")
    assert jwks.fetches == 0


@pytest.mark.parametrize("token", ["garbage", "a.b.c", "a b", "....", "e30.e30.e30"])
def test_malformed_token(client: TestClient, jwks: JwksServer, token: str) -> None:
    assert_error(get(client, token), 401, "invalid_token")
    assert jwks.fetches == 0


@pytest.mark.parametrize(
    "claims",
    [
        {"exp": int(time.time()) - 120},
        {"exp": "soon"},
        {"iss": "https://other.supabase.co/auth/v1"},
        {"iss": f"{ISSUER}/"},
        {"aud": "anon"},
        {"nbf": int(time.time()) + 3600},
        {"exp": None},
        {"iss": None},
        {"aud": None},
    ],
)
def test_bad_claims(
    client: TestClient, signing_key: SigningKey, user: uuid.UUID, claims: dict
) -> None:
    token = signing_key.token(user, **claims)

    response = get(client, token)

    assert_error(response, 401, "invalid_token")
    assert token not in response.text


@pytest.mark.parametrize("sub", ["", "not-a-uuid", "123"])
def test_sub_must_be_a_uuid(client: TestClient, signing_key: SigningKey, sub: str) -> None:
    assert_error(get(client, signing_key.token(sub)), 401, "invalid_token")


def test_missing_sub(client: TestClient, signing_key: SigningKey, user: uuid.UUID) -> None:
    assert_error(get(client, signing_key.token(user, sub=None)), 401, "invalid_token")


def test_small_clock_difference_is_allowed(
    client: TestClient, signing_key: SigningKey, user: uuid.UUID
) -> None:
    token = signing_key.token(user, exp=int(time.time()) - 5)

    assert get(client, token).status_code == 200


def test_signed_by_another_key_with_the_same_id(
    client: TestClient, user: uuid.UUID
) -> None:
    forger = SigningKey("current-key")

    assert_error(get(client, forger.token(user)), 401, "invalid_token")


def test_unsigned_token(client: TestClient, user: uuid.UUID) -> None:
    token = jwt.encode(
        {"sub": str(user), "iss": ISSUER, "aud": "authenticated", "exp": 2**32},
        None,
        algorithm="none",
        headers={"kid": "current-key"},
    )

    assert_error(get(client, token), 401, "invalid_token")


def test_hmac_token_forged_with_the_public_key(
    client: TestClient, signing_key: SigningKey, user: uuid.UUID
) -> None:
    public_pem = signing_key.private.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    claims = {"sub": str(user), "iss": ISSUER, "aud": "authenticated", "exp": 2**32}
    signed = f"{segment({'alg': 'HS256', 'kid': 'current-key'})}.{segment(claims)}"
    mac = hmac.new(public_pem, signed.encode(), hashlib.sha256).digest()
    token = f"{signed}.{base64.urlsafe_b64encode(mac).rstrip(b'=').decode()}"

    assert_error(get(client, token), 401, "invalid_token")


def test_unknown_key_id(
    client: TestClient, signing_key: SigningKey, user: uuid.UUID
) -> None:
    token = signing_key.token(user, key_id="nobody")

    assert_error(get(client, token), 401, "invalid_token")


def test_key_rotation(
    client: TestClient,
    jwks: JwksServer,
    clock: Clock,
    signing_key: SigningKey,
    user: uuid.UUID,
) -> None:
    assert get(client, signing_key.token(user)).status_code == 200
    new_key = SigningKey("next-key")
    jwks.keys = [new_key]
    clock.now += signing_keys.COOLDOWN_SECONDS

    assert get(client, new_key.token(user)).status_code == 200
    assert_error(get(client, signing_key.token(user)), 401, "invalid_token")
    assert jwks.fetches == 2


def test_revoked_key_is_dropped_after_the_lifespan(
    client: TestClient,
    jwks: JwksServer,
    clock: Clock,
    signing_key: SigningKey,
    user: uuid.UUID,
) -> None:
    assert get(client, signing_key.token(user)).status_code == 200
    jwks.keys = [SigningKey("next-key")]
    clock.now += signing_keys.LIFESPAN_SECONDS

    assert_error(get(client, signing_key.token(user)), 401, "invalid_token")


def test_random_key_ids_do_not_cause_a_fetch_each(
    client: TestClient,
    jwks: JwksServer,
    clock: Clock,
    signing_key: SigningKey,
    user: uuid.UUID,
) -> None:
    tokens = [signing_key.token(user, key_id=str(uuid.uuid4())) for _ in range(30)]
    with ThreadPoolExecutor(10) as threads:
        responses = list(threads.map(lambda token: get(client, token), tokens))

    assert {response.status_code for response in responses} == {401}
    assert jwks.fetches == 1
    clock.now += signing_keys.COOLDOWN_SECONDS
    for token in tokens:
        get(client, token)
    assert jwks.fetches == 2


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (500, b"oops"),
        (302, b""),
        (200, b"not json"),
        (200, b"[]"),
        (200, b'{"keys": []}'),
        (200, b"\xff\xfe\xff"),
    ],
)
def test_broken_key_endpoint_gives_503(
    client: TestClient,
    jwks: JwksServer,
    signing_key: SigningKey,
    user: uuid.UUID,
    status: int,
    body: bytes,
) -> None:
    jwks.status, jwks.body = status, body

    assert_error(get(client, signing_key.token(user)), 503, "auth_unavailable")
    # The failure is remembered for a while, not retried by every request.
    assert_error(get(client, signing_key.token(user)), 503, "auth_unavailable")
    assert jwks.fetches == 1


def test_unreachable_key_endpoint_then_recovery(
    client: TestClient,
    jwks: JwksServer,
    clock: Clock,
    signing_key: SigningKey,
    user: uuid.UUID,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client.app.state.signing_keys = SigningKeys("http://127.0.0.1:1/jwks.json")
    token = signing_key.token(user)

    with caplog.at_level(logging.WARNING):
        assert_error(get(client, token), 503, "auth_unavailable")
    assert "signing keys" in caplog.text
    assert token not in caplog.text

    client.app.state.signing_keys._client.uri = jwks.url
    clock.now += signing_keys.COOLDOWN_SECONDS
    assert get(client, token).status_code == 200


def test_slow_key_endpoint_times_out_without_blocking_others(
    client: TestClient,
    jwks: JwksServer,
    signing_key: SigningKey,
    user: uuid.UUID,
) -> None:
    client.app.state.signing_keys._client.timeout = 0.5
    jwks.delay = 2
    with ThreadPoolExecutor(1) as threads:
        slow = threads.submit(get, client, signing_key.token(user))
        time.sleep(0.1)
        started = time.monotonic()
        assert client.get("/health").status_code == 200
        assert time.monotonic() - started < 0.3
        assert_error(slow.result(), 503, "auth_unavailable")


@pytest.mark.parametrize("age", [0, signing_keys.LIFESPAN_SECONDS])
def test_cached_key_works_while_endpoint_is_down(
    client: TestClient,
    jwks: JwksServer,
    clock: Clock,
    signing_key: SigningKey,
    user: uuid.UUID,
    age: int,
) -> None:
    assert get(client, signing_key.token(user)).status_code == 200
    jwks.status = 500
    clock.now += age

    assert get(client, signing_key.token(user)).status_code == 200


@pytest.mark.parametrize("status", ["deactivated", "archived", "deleted"])
def test_inactive_user(
    client: TestClient,
    signing_key: SigningKey,
    make_user: Callable[..., uuid.UUID],
    status: str,
) -> None:
    response = get(client, signing_key.token(make_user(status)))

    assert_error(response, 403, "user_not_active")
    assert pool(client).checkedout() == 0


def test_unknown_user(client: TestClient, signing_key: SigningKey) -> None:
    response = get(client, signing_key.token(uuid.uuid4()))

    assert_error(response, 403, "user_not_active")


def test_status_is_checked_on_every_request(
    client: TestClient,
    database: LocalDatabase,
    signing_key: SigningKey,
    user: uuid.UUID,
) -> None:
    token = signing_key.token(user)
    assert get(client, token).status_code == 200
    with database.admin() as admin:
        admin.execute(
            "UPDATE domain.users SET status = 'deactivated' WHERE id = %s", [user]
        )

    assert_error(get(client, token), 403, "user_not_active")


def test_role_reads_only_user_id_and_status(
    database: LocalDatabase, user: uuid.UUID
) -> None:
    with psycopg.connect(database.service_url, autocommit=True) as service:
        row = service.execute(
            "SELECT id, status FROM domain.users WHERE id = %s", [user]
        ).fetchone()
        assert row == (user, "active")

        for columns in ("username", "created_at", "*"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                service.execute(f"SELECT {columns} FROM domain.users")


@pytest.mark.parametrize("path", ["/bad-sql", "/forbidden-sql"])
def test_programming_errors_stay_500(
    client: TestClient, signing_key: SigningKey, user: uuid.UUID, path: str
) -> None:
    response = get(client, signing_key.token(user), path)

    assert_error(response, 500, "internal_error")
    assert pool(client).checkedout() == 0


def test_connection_is_returned_after_an_error(client: TestClient) -> None:
    for _ in range(app_database.POOL_SIZE + 1):
        assert client.get("/holds-connection").status_code == 500

    assert pool(client).checkedout() == 0


def test_database_down(
    jwks: JwksServer,
    signing_key: SigningKey,
    caplog: pytest.LogCaptureFixture,
) -> None:
    url = "postgresql://post_creator:s3cret-marker@127.0.0.1:1/postgres"
    with build_client(url, jwks) as client:
        client.app.state.signing_keys = SigningKeys(jwks.url)
        assert client.get("/health").status_code == 200
        token = signing_key.token(uuid.uuid4())
        response = get(client, token)

    assert_error(response, 503, "database_unavailable")
    assert "Database unavailable" in caplog.text
    assert "s3cret-marker" not in caplog.text + response.text
    assert token not in caplog.text


def test_statement_timeout(client: TestClient, database: LocalDatabase) -> None:
    setting = "ALTER ROLE post_creator IN DATABASE post_creator_test"
    with database.admin() as admin:
        admin.execute(f"{setting} SET statement_timeout = '200ms'")
        try:
            response = client.get("/slow-sql")
        finally:
            admin.execute(f"{setting} RESET statement_timeout")

    assert_error(response, 503, "database_unavailable")
    assert pool(client).checkedout() == 0


def test_pool_timeout(
    database: LocalDatabase,
    jwks: JwksServer,
    signing_key: SigningKey,
    user: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(app_database, "POOL_SIZE", 1)
    monkeypatch.setattr(app_database, "POOL_TIMEOUT_SECONDS", 0.2)
    with build_client(database.service_url, jwks) as client:
        client.app.state.signing_keys = SigningKeys(jwks.url)
        engine = client.app.state.sessions.kw["bind"]
        held = client.portal.call(engine.connect().start)
        try:
            response = get(client, signing_key.token(user))
        finally:
            client.portal.call(held.close)

        assert_error(response, 503, "database_unavailable")
        assert get(client, signing_key.token(user)).status_code == 200


def test_dropped_connection_is_replaced(
    client: TestClient,
    database: LocalDatabase,
    signing_key: SigningKey,
    user: uuid.UUID,
) -> None:
    assert get(client, signing_key.token(user)).status_code == 200
    with database.admin() as admin:
        admin.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
            " WHERE usename = 'post_creator'"
        )

    assert get(client, signing_key.token(user)).status_code == 200


def test_concurrent_requests_keep_users_apart(
    client: TestClient,
    jwks: JwksServer,
    signing_key: SigningKey,
    make_user: Callable[..., uuid.UUID],
) -> None:
    users = [make_user("active" if n % 4 else "deactivated") for n in range(20)] * 3

    with ThreadPoolExecutor(30) as threads:
        responses = list(
            threads.map(lambda user: get(client, signing_key.token(user)), users)
        )

    for n, (user, response) in enumerate(zip(users, responses)):
        if n % 20 % 4:
            assert response.json() == {"user_id": str(user)}
        else:
            assert_error(response, 403, "user_not_active")
    assert jwks.fetches == 1
    assert pool(client).checkedout() == 0
    assert pool(client).checkedin() <= app_database.POOL_SIZE
