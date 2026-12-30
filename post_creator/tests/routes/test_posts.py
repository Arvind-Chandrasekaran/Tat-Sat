import json
import logging
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
from time import monotonic

import pytest
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from app.clients.storage import media_path
from app.security.signing_keys import SigningKeys
from tests.conftest import KEY, assert_unavailable, build_app
from tests.support.auth_fakes import JwksServer, SigningKey
from tests.support.database import LocalDatabase
from tests.support.storage_fakes import BUCKET_NOT_FOUND, INFO_PREFIX, StorageServer, error_reply

SECRET = "s3cret-marker"


@pytest.fixture
def token(signing_key: SigningKey, user: uuid.UUID) -> str:
    return signing_key.token(user)


@pytest.fixture
def upload(server: StorageServer, user: uuid.UUID) -> Callable[..., str]:
    """Put a file in the fake Storage and return its media ID."""

    def put(content_type: str = "image/png", owner: uuid.UUID | None = None) -> str:
        media_id = uuid.uuid4()
        path = media_path(owner or user, media_id)
        server.files[f"post_media/{path}"] = content_type
        return str(media_id)

    return put


@pytest.fixture
def add_post(database: LocalDatabase) -> Callable[..., str]:
    """Insert a post directly, to act as a parent."""

    def add(owner: uuid.UUID, visibility: str = "public", status: str = "active") -> str:
        post_id = uuid.uuid4()
        with database.admin() as admin:
            admin.execute(
                "INSERT INTO domain.posts"
                " (id, user_id, text, post_status, post_user_visibility)"
                " VALUES (%s, %s, 'parent', %s, %s)",
                [post_id, owner, status, visibility],
            )
        return str(post_id)

    return add


def body(**fields) -> dict:
    return {"id": str(uuid.uuid4()), "text": "Hello", "visibility": "public"} | fields


def create(client: TestClient, token: str, payload: dict):
    # json.dumps escapes lone surrogates; the client's own encoder cannot send them.
    return client.post(
        "/posts",
        content=json.dumps(payload),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
    )


def rows(database: LocalDatabase, post_id: str) -> tuple[list[dict], list[dict]]:
    with database.admin() as admin:
        cursor = admin.cursor(row_factory=dict_row)
        posts = cursor.execute(
            "SELECT * FROM domain.posts WHERE id = %s", [post_id]
        ).fetchall()
        media = cursor.execute(
            "SELECT * FROM domain.post_media WHERE post_id = %s ORDER BY display_order",
            [post_id],
        ).fetchall()
    return posts, media


def assert_error(response, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == code


def pool(client: TestClient):
    return client.app.state.sessions.kw["bind"].pool


def test_text_only_post(
    client: TestClient,
    database: LocalDatabase,
    server: StorageServer,
    token: str,
    user: uuid.UUID,
) -> None:
    payload = body()

    response = create(client, token, payload)

    assert response.status_code == 201, response.text
    result = response.json()
    created_at = result.pop("created_at")
    assert result == {
        "id": payload["id"],
        "text": "Hello",
        "long_text": None,
        "external_link": None,
        "visibility": "public",
        "status": "active",
        "parent_post_id": None,
        "media": [],
    }
    [post], media = rows(database, payload["id"])
    assert post["user_id"] == user
    assert post["created_at"] == datetime.fromisoformat(created_at)
    assert media == []
    assert server.requests == []
    assert pool(client).checkedout() == 0


def test_full_post(
    client: TestClient,
    database: LocalDatabase,
    server: StorageServer,
    token: str,
    user: uuid.UUID,
    upload: Callable[..., str],
    add_post: Callable[..., str],
) -> None:
    parent = add_post(user)
    types = ["video/mp4", "image/jpeg", "audio/mpeg", "application/pdf"]
    media_ids = [upload(content_type) for content_type in types]
    payload = body(
        text="  keep my spaces \n",
        long_text="Long\ttext",
        external_link="HTTPS://Example.com",
        visibility="private",
        parent_post_id=parent,
        media_ids=media_ids,
    )

    response = create(client, token, payload)

    assert response.status_code == 201, response.text
    result = response.json()
    expected_types = ["video", "image", "audio", "UNKNOWN"]
    assert result["media"] == [
        {"media_id": media_id, "media_type": kind, "status": "active"}
        for media_id, kind in zip(media_ids, expected_types)
    ]
    assert result["text"] == "  keep my spaces \n"
    assert result["external_link"] == "https://example.com/"
    assert result["visibility"] == "private"
    assert result["parent_post_id"] == parent

    [post], media = rows(database, payload["id"])
    assert post["user_id"] == user
    assert post["text"] == "  keep my spaces \n"
    assert post["long_text"] == "Long\ttext"
    assert post["external_link"] == "https://example.com/"
    assert str(post["parent_post_id"]) == parent
    assert post["post_status"] == "active"
    assert post["post_user_visibility"] == "private"
    assert post["messaging_queue_name"] is None
    assert post["messaging_queue_post_id"] is None
    assert [row["display_order"] for row in media] == [1, 2, 3, 4]
    assert [row["media_type"] for row in media] == expected_types
    assert [row["storage_path"] for row in media] == [
        f"{user}/{media_id}" for media_id in media_ids
    ]
    assert {row["post_media_status"] for row in media} == {"active"}
    assert [request.path for request in server.requests] == [
        f"{INFO_PREFIX}post_media/{user}/{media_id}" for media_id in media_ids
    ]
    assert server.requests[0].headers["apikey"] == KEY

    replay = create(client, token, payload)
    assert replay.status_code == 200
    assert replay.json() == result


@pytest.mark.parametrize(
    "fields",
    [
        {"text": "a"},
        {"text": "a" * 280},
        {"text": "\U0001f600" * 280},
        {"long_text": ""},
        {"long_text": "\U0001f600" * 10_000},
        {"external_link": "http://a.example/" + "a" * (2048 - 17)},
        {"external_link": None, "long_text": None, "parent_post_id": None},
        {"media_ids": []},
    ],
)
def test_values_at_the_boundaries(client: TestClient, token: str, fields: dict) -> None:
    response = create(client, token, body(**fields))

    assert response.status_code == 201, response.text
    for name in ("text", "long_text", "external_link"):
        if name in fields:
            assert response.json()[name] == fields[name]


def test_largest_post_fits_the_body_limit(
    client: TestClient, token: str, upload: Callable[..., str]
) -> None:
    # json.dumps writes each emoji as a \uXXXX\uXXXX pair, its longest form.
    payload = body(
        text="\U0001f600" * 280,
        long_text="\U0001f600" * 10_000,
        external_link="http://a.example/" + "a" * (2048 - 17),
        media_ids=[upload() for _ in range(4)],
    )

    response = create(client, token, payload)

    assert response.status_code == 201, response.text


SAME_ID = str(uuid.uuid4())


@pytest.mark.parametrize(
    ("fields", "field", "reason"),
    [
        ({"id": None}, "id", "uuid_type"),
        ({"id": SECRET}, "id", "uuid_parsing"),
        ({"id": 5}, "id", "uuid_type"),
        ({"text": ""}, "text", "string_too_short"),
        ({"text": " \n\t\u3000"}, "text", "blank_text"),
        ({"text": SECRET + "a" * 268}, "text", "string_too_long"),
        ({"text": "\U0001f600" * 281}, "text", "string_too_long"),
        ({"text": 5}, "text", "string_type"),
        ({"text": None}, "text", "string_type"),
        ({"text": SECRET + "\x00"}, "text", "null_character"),
        ({"text": SECRET + "\ud800"}, "text", "invalid_unicode"),
        ({"long_text": "a" * 10_001}, "long_text", "string_too_long"),
        ({"long_text": SECRET + "\x00"}, "long_text", "null_character"),
        ({"long_text": SECRET + "\udfff"}, "long_text", "invalid_unicode"),
        ({"external_link": ""}, "external_link", "url_parsing"),
        ({"external_link": SECRET}, "external_link", "url_parsing"),
        ({"external_link": f"ftp://{SECRET}"}, "external_link", "url_scheme"),
        ({"external_link": f"javascript:{SECRET}"}, "external_link", "url_scheme"),
        ({"external_link": "https://"}, "external_link", "url_parsing"),
        ({"external_link": 5}, "external_link", "url_type"),
        (
            {"external_link": "http://a.example/" + "a" * (2049 - 17)},
            "external_link",
            "url_too_long",
        ),
        # Short as sent, too long once percent-encoded.
        (
            {"external_link": "http://a.example/" + "é" * 400},
            "external_link",
            "url_too_long",
        ),
        ({"external_link": "http://a.example/\x00"}, "external_link", "null_character"),
        (
            {"external_link": "http://a.example/\ud800"},
            "external_link",
            "invalid_unicode",
        ),
        ({"visibility": None}, "visibility", "enum"),
        ({"visibility": "PUBLIC"}, "visibility", "enum"),
        ({"visibility": SECRET}, "visibility", "enum"),
        ({"parent_post_id": SECRET}, "parent_post_id", "uuid_parsing"),
        (
            {"id": SAME_ID, "parent_post_id": SAME_ID.upper()},
            "parent_post_id",
            "parent_is_self",
        ),
        ({"media_ids": None}, "media_ids", "list_type"),
        ({"media_ids": SECRET}, "media_ids", "list_type"),
        ({"media_ids": [SECRET]}, "media_ids.0", "uuid_parsing"),
        (
            {"media_ids": [str(uuid.uuid4()) for _ in range(5)]},
            "media_ids",
            "too_long",
        ),
        ({"media_ids": [SAME_ID, SAME_ID.upper()]}, "media_ids", "duplicate_media"),
        ({"user_id": str(uuid.uuid4())}, "user_id", "extra_forbidden"),
        ({"status": SECRET}, "status", "extra_forbidden"),
    ],
)
def test_invalid_body(
    client: TestClient,
    server: StorageServer,
    token: str,
    fields: dict,
    field: str,
    reason: str,
) -> None:
    response = create(client, token, body(**fields))

    assert_error(response, 422, "invalid_request")
    assert response.json()["error"]["fields"] == [
        {"field": f"body.{field}", "reason": reason}
    ]
    assert SECRET not in response.text
    assert server.requests == []


@pytest.mark.parametrize("name", ["id", "text", "visibility"])
def test_required_fields(client: TestClient, token: str, name: str) -> None:
    payload = body()
    del payload[name]

    response = create(client, token, payload)

    assert response.json()["error"]["fields"] == [
        {"field": f"body.{name}", "reason": "missing"}
    ]


def test_parents(
    client: TestClient,
    database: LocalDatabase,
    token: str,
    user: uuid.UUID,
    make_user: Callable[..., uuid.UUID],
    add_post: Callable[..., str],
) -> None:
    other = make_user()
    for parent in (add_post(other), add_post(user, "private"), add_post(user)):
        response = create(client, token, body(parent_post_id=parent))
        assert response.status_code == 201, response.text
        assert response.json()["parent_post_id"] == parent

    refused = [add_post(other, "private"), str(uuid.uuid4())]
    for status in ("deleted", "pending", "rejected"):
        refused += [add_post(other, status=status), add_post(user, status=status)]
    errors = []
    for parent in refused:
        payload = body(parent_post_id=parent)
        response = create(client, token, payload)
        assert_error(response, 422, "parent_not_available")
        errors.append(response.text)
        assert rows(database, payload["id"]) == ([], [])
    assert len(set(errors)) == 1


def test_parent_is_checked_before_media(
    client: TestClient, server: StorageServer, token: str
) -> None:
    payload = body(parent_post_id=str(uuid.uuid4()), media_ids=[str(uuid.uuid4())])

    assert_error(create(client, token, payload), 422, "parent_not_available")
    assert server.requests == []


def test_parent_deleted_between_check_and_insert(
    client: TestClient,
    database: LocalDatabase,
    server: StorageServer,
    token: str,
    user: uuid.UUID,
    upload: Callable[..., str],
    add_post: Callable[..., str],
) -> None:
    parent = add_post(user)

    def delete_parent() -> None:
        with database.admin() as admin:
            admin.execute("DELETE FROM domain.posts WHERE id = %s", [parent])

    server.on_request = delete_parent
    payload = body(parent_post_id=parent, media_ids=[upload()])

    assert_error(create(client, token, payload), 422, "parent_not_available")
    assert rows(database, payload["id"]) == ([], [])
    assert pool(client).checkedout() == 0


@pytest.mark.parametrize("missing", ["never uploaded", "another user's"])
def test_media_not_found(
    client: TestClient,
    database: LocalDatabase,
    server: StorageServer,
    token: str,
    user: uuid.UUID,
    upload: Callable[..., str],
    make_user: Callable[..., uuid.UUID],
    missing: str,
) -> None:
    if missing == "another user's":
        media_id = upload(owner=make_user())
    else:
        media_id = str(uuid.uuid4())
    payload = body(media_ids=[upload(), media_id, upload()])

    response = create(client, token, payload)

    assert_error(response, 422, "media_not_found")
    assert media_id in response.json()["error"]["message"]
    assert rows(database, payload["id"]) == ([], [])
    # Looked up under the caller's own path, and nothing after the failure.
    assert server.requests[-1].path.endswith(f"/{user}/{media_id}")
    assert len(server.requests) == 2


@pytest.mark.parametrize(
    ("content_type", "media_type"),
    [
        ("image/png", "image"),
        ("VIDEO/MP4", "video"),
        ("Audio/ogg; codecs=opus", "audio"),
        (" image/svg+xml ;charset=utf-8", "image"),
        ("image;x=y", "image"),
        ("text/plain", "UNKNOWN"),
        ("application/octet-stream", "UNKNOWN"),
        ("imagex/png", "UNKNOWN"),
        ("unknown/thing", "UNKNOWN"),
        ("", "UNKNOWN"),
    ],
)
def test_media_type(
    client: TestClient,
    token: str,
    upload: Callable[..., str],
    content_type: str,
    media_type: str,
) -> None:
    response = create(client, token, body(media_ids=[upload(content_type)]))

    assert response.status_code == 201, response.text
    assert response.json()["media"][0]["media_type"] == media_type


def test_same_file_in_two_posts(
    client: TestClient, token: str, upload: Callable[..., str]
) -> None:
    media_id = upload()

    for _ in range(2):
        response = create(client, token, body(media_ids=[media_id]))
        assert response.status_code == 201, response.text
        assert response.json()["media"][0]["media_id"] == media_id


def info_body(**changes) -> bytes:
    return json.dumps({"name": "a", "size": 1} | changes).encode()


@pytest.mark.parametrize(
    ("status", "reply"),
    [
        (400, BUCKET_NOT_FOUND),
        (400, error_reply("403", "AccessDenied", "Unauthorized", KEY)),
        (500, error_reply("500", "InternalError", "Internal", KEY)),
        # A 404 that does not say the object is missing.
        (404, b"<html>gateway</html>"),
        (404, b'{"message": "no route"}'),
        (400, error_reply("400", "InvalidKey", "not_found", KEY)),
        (302, b""),
        (200, b""),
        (200, b"not json"),
        (200, b"[]"),
        (200, b"null"),
        (200, b'"image/png"'),
        (200, info_body()),
        (200, info_body(content_type=None)),
        (200, info_body(content_type=5)),
        (200, info_body(metadata={"mimetype": "image/png"})),
        (200, info_body(contentType="image/png")),
    ],
)
def test_storage_outage(
    client: TestClient,
    database: LocalDatabase,
    server: StorageServer,
    token: str,
    upload: Callable[..., str],
    caplog: pytest.LogCaptureFixture,
    status: int,
    reply: bytes,
) -> None:
    payload = body(media_ids=[upload()])
    server.status, server.body = status, reply

    with caplog.at_level(logging.DEBUG):
        response = create(client, token, payload)

    assert_unavailable(response)
    assert "Storage unavailable" in caplog.text
    assert KEY not in caplog.text + response.text
    assert rows(database, payload["id"]) == ([], [])


def test_storage_unreachable(
    connect: Callable[..., TestClient],
    database: LocalDatabase,
    token: str,
) -> None:
    client = connect("http://127.0.0.1:1")
    payload = body(media_ids=[str(uuid.uuid4())])

    assert_unavailable(create(client, token, payload))
    assert rows(database, payload["id"]) == ([], [])
    # A post without media does not need Storage.
    assert create(client, token, body()).status_code == 201


def test_retry_returns_the_original(
    client: TestClient,
    database: LocalDatabase,
    server: StorageServer,
    token: str,
    user: uuid.UUID,
    upload: Callable[..., str],
    add_post: Callable[..., str],
) -> None:
    parent = add_post(user)
    payload = body(parent_post_id=parent, media_ids=[upload(), upload("video/mp4")])
    first = create(client, token, payload)
    assert first.status_code == 201, first.text

    # Neither Storage nor the parent is needed again.
    with database.admin() as admin:
        admin.execute(
            "UPDATE domain.posts SET post_status = 'deleted' WHERE id = %s", [parent]
        )
    server.status = 500
    server.requests.clear()
    changed = body(
        id=payload["id"],
        text="Different",
        visibility="private",
        parent_post_id=str(uuid.uuid4()),
        media_ids=[str(uuid.uuid4())],
    )
    for retry in (payload, changed):
        response = create(client, token, retry)
        assert response.status_code == 200, response.text
        assert response.json() == first.json()
    assert server.requests == []
    [post], media = rows(database, payload["id"])
    assert post["text"] == "Hello"
    assert len(media) == 2

    with database.admin() as admin:
        admin.execute(
            "UPDATE domain.posts SET post_status = 'rejected' WHERE id = %s",
            [payload["id"]],
        )
        admin.execute(
            "UPDATE domain.post_media SET post_media_status = (CASE display_order"
            " WHEN 1 THEN 'rejected' ELSE 'deleted' END)::domain.post_media_status"
            " WHERE post_id = %s",
            [payload["id"]],
        )
    response = create(client, token, payload)
    assert response.status_code == 200
    assert response.json()["status"] == "rejected"
    assert [item["status"] for item in response.json()["media"]] == [
        "rejected",
        "deleted",
    ]


@pytest.mark.parametrize("visibility", ["public", "private"])
def test_someone_elses_id(
    client: TestClient,
    database: LocalDatabase,
    server: StorageServer,
    token: str,
    make_user: Callable[..., uuid.UUID],
    add_post: Callable[..., str],
    visibility: str,
) -> None:
    taken = add_post(make_user(), visibility)
    payload = body(
        id=taken,
        parent_post_id=str(uuid.uuid4()),
        media_ids=[str(uuid.uuid4())],
    )

    response = create(client, token, payload)

    assert response.status_code == 409
    assert response.json() == {
        "error": {"code": "post_id_taken", "message": "This post ID is already in use."}
    }
    assert server.requests == []
    assert rows(database, taken)[0][0]["text"] == "parent"


@pytest.mark.parametrize("attempt", range(3))
def test_simultaneous_identical_requests(
    client: TestClient,
    database: LocalDatabase,
    server: StorageServer,
    token: str,
    upload: Callable[..., str],
    attempt: int,
) -> None:
    payload = body(media_ids=[upload(), upload()])
    # Slow enough that every request passes the first check before any inserts.
    server.delay = 0.3

    with ThreadPoolExecutor(12) as threads:
        responses = list(
            threads.map(lambda _: create(client, token, payload), range(12))
        )

    assert len(server.requests) == 24
    assert sorted(r.status_code for r in responses) == [200] * 11 + [201]
    assert all(r.json() == responses[0].json() for r in responses)
    posts, media = rows(database, payload["id"])
    assert len(posts) == 1
    assert len(media) == 2
    assert pool(client).checkedout() == 0


@pytest.mark.parametrize("attempt", range(3))
def test_simultaneous_text_only_requests(
    client: TestClient, database: LocalDatabase, token: str, attempt: int
) -> None:
    payload = body()

    with ThreadPoolExecutor(12) as threads:
        responses = list(
            threads.map(lambda _: create(client, token, payload), range(12))
        )

    assert sorted(r.status_code for r in responses) == [200] * 11 + [201]
    assert len(rows(database, payload["id"])[0]) == 1


@pytest.mark.parametrize("attempt", range(3))
def test_simultaneous_same_id_from_two_users(
    client: TestClient,
    database: LocalDatabase,
    server: StorageServer,
    signing_key: SigningKey,
    make_user: Callable[..., uuid.UUID],
    upload: Callable[..., str],
    attempt: int,
) -> None:
    users = [make_user(), make_user()]
    post_id = str(uuid.uuid4())
    requests = [
        (signing_key.token(u), body(id=post_id, media_ids=[upload(owner=u)]))
        for u in users
    ]
    server.delay = 0.3

    with ThreadPoolExecutor(2) as threads:
        responses = list(threads.map(lambda r: create(client, *r), requests))

    assert len(server.requests) == 2
    assert sorted(r.status_code for r in responses) == [201, 409]
    winner = users[[r.status_code for r in responses].index(201)]
    [post], [media] = rows(database, post_id)
    assert post["user_id"] == winner
    assert media["storage_path"].startswith(f"{winner}/")


@contextmanager
def failing_media_insert(database: LocalDatabase, errcode: str) -> Iterator[None]:
    """Make the database refuse the second media row of any post."""
    with database.admin() as admin:
        admin.execute(
            "CREATE FUNCTION public.refuse_media() RETURNS trigger LANGUAGE plpgsql"
            f" AS $$ BEGIN RAISE EXCEPTION USING ERRCODE = '{errcode}'; END $$"
        )
        admin.execute(
            "CREATE TRIGGER refuse_media BEFORE INSERT ON domain.post_media"
            " FOR EACH ROW WHEN (NEW.display_order = 2)"
            " EXECUTE FUNCTION public.refuse_media()"
        )
        try:
            yield
        finally:
            admin.execute("DROP FUNCTION public.refuse_media CASCADE")


# A unique violation here must not pass for a repeated post.
@pytest.mark.parametrize("errcode", ["raise_exception", "unique_violation"])
def test_failed_media_insert_rolls_back(
    client: TestClient,
    database: LocalDatabase,
    token: str,
    upload: Callable[..., str],
    errcode: str,
) -> None:
    payload = body(media_ids=[upload(), upload()])

    with failing_media_insert(database, errcode):
        response = create(client, token, payload)

    assert_error(response, 500, "internal_error")
    assert rows(database, payload["id"]) == ([], [])
    assert pool(client).checkedout() == 0
    assert create(client, token, payload).status_code == 201


def test_lookups_are_sequential_and_hold_no_db_connection(
    client: TestClient,
    server: StorageServer,
    token: str,
    upload: Callable[..., str],
) -> None:
    seen: list[tuple[int, float]] = []
    server.on_request = lambda: seen.append((pool(client).checkedout(), monotonic()))
    server.delay = 0.2

    response = create(client, token, body(media_ids=[upload() for _ in range(4)]))

    assert response.status_code == 201, response.text
    assert [held for held, _ in seen] == [0, 0, 0, 0]
    starts = [start for _, start in seen]
    assert all(later - earlier >= 0.2 for earlier, later in zip(starts, starts[1:]))


def test_slow_storage_does_not_block_other_requests(
    client: TestClient,
    server: StorageServer,
    token: str,
    upload: Callable[..., str],
) -> None:
    server.delay = 1
    media_id = upload()
    started = monotonic()

    # More requests than the database pool has connections.
    with ThreadPoolExecutor(12) as threads:
        slow = [
            threads.submit(create, client, token, body(media_ids=[media_id]))
            for _ in range(12)
        ]
        assert create(client, token, body()).status_code == 201
        assert not any(request.done() for request in slow)
        assert {request.result().status_code for request in slow} == {201}

    # One after another, they would take 12 seconds.
    assert monotonic() - started < 6


def test_database_stops_answering_before_the_insert(
    client: TestClient,
    database: LocalDatabase,
    server: StorageServer,
    token: str,
    upload: Callable[..., str],
) -> None:
    payload = body(media_ids=[upload()])

    with database.admin() as admin:
        server.on_request = lambda: admin.execute(
            "BEGIN; LOCK TABLE domain.posts IN EXCLUSIVE MODE"
        )
        try:
            # Gives up at the role's statement timeout.
            response = create(client, token, payload)
        finally:
            admin.execute("ROLLBACK")

    assert_error(response, 503, "database_unavailable")
    assert rows(database, payload["id"]) == ([], [])


def test_database_down(
    database: LocalDatabase,
    jwks: JwksServer,
    signing_key: SigningKey,
) -> None:
    app = build_app(database, database_url="postgresql://u:p@127.0.0.1:1/postgres")
    with TestClient(app) as client:
        client.app.state.signing_keys = SigningKeys(jwks.url)
        response = create(client, signing_key.token(uuid.uuid4()), body())

    assert_error(response, 503, "database_unavailable")


def test_unauthorized(
    client: TestClient,
    server: StorageServer,
    signing_key: SigningKey,
    make_user: Callable[..., uuid.UUID],
) -> None:
    payload = body(media_ids=[str(uuid.uuid4())])

    assert_error(client.post("/posts", json=payload), 401, "missing_token")
    assert_error(create(client, "garbage", payload), 401, "invalid_token")
    token = signing_key.token(make_user("deactivated"))
    assert_error(create(client, token, payload), 403, "user_not_active")
    assert server.requests == []
