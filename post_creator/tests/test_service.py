import asyncio
import uuid

import pytest

from app import errors
from app.schemas import CreatePostRequest
from app.service import PostService


@pytest.fixture
def create(sessions):
    service = PostService(sessions)

    async def run(user_id, key=None, **body):
        body.setdefault("text", "hello")
        return await service.create_post(user_id, key or uuid.uuid4(), CreatePostRequest(**body))

    return run


def count_posts(sql, user_id):
    return sql("SELECT count(*) FROM domain.posts WHERE user_id = :u", u=user_id)[0][0]


def test_stores_post_and_media_in_order(create, make_user, make_media, sql, run_async):
    user = make_user()
    video = make_media(user, "video/mp4")
    image = make_media(user, "image/png")

    result = run_async(create(user, media_ids=[video, image], long_text="more"))

    assert result.created
    assert [(m.media_id, m.media_type.value, m.display_order) for m in result.post.media] == [
        (video, "video", 1),
        (image, "image", 2),
    ]
    rows = sql(
        "SELECT storage_path, media_type::text, display_order, post_media_status::text "
        "FROM domain.post_media WHERE post_id = :p ORDER BY display_order",
        p=result.post.id,
    )
    assert [tuple(r) for r in rows] == [
        (f"{user}/{video}", "video", 1, "active"),
        (f"{user}/{image}", "image", 2, "active"),
    ]
    status = sql("SELECT post_status::text FROM domain.posts WHERE id = :p", p=result.post.id)
    assert status[0][0] == "active"


def test_retry_with_same_key_returns_the_first_post(create, make_user, make_media, sql, run_async):
    user, key = make_user(), uuid.uuid4()
    media = make_media(user)

    first = run_async(create(user, key, media_ids=[media]))
    second = run_async(create(user, key, media_ids=[media]))

    assert second.post == first.post
    assert not second.created
    assert count_posts(sql, user) == 1


def test_concurrent_retries_create_one_post(create, make_user, sql, run_async):
    user, key = make_user(), uuid.uuid4()

    async def race():
        return await asyncio.gather(*(create(user, key) for _ in range(5)))

    results = run_async(race())

    assert sum(r.created for r in results) == 1
    assert len({r.post.id for r in results}) == 1
    assert count_posts(sql, user) == 1


def test_same_key_with_a_different_body_is_a_conflict(create, make_user, run_async):
    user, key = make_user(), uuid.uuid4()
    run_async(create(user, key, text="one"))
    with pytest.raises(errors.IdempotencyConflict):
        run_async(create(user, key, text="two"))


def test_two_users_may_use_the_same_key(create, make_user, run_async):
    key = uuid.uuid4()
    first = run_async(create(make_user(), key))
    second = run_async(create(make_user(), key))
    assert first.post.id != second.post.id


@pytest.mark.parametrize("status", ["deactivated", "archived", "deleted"])
def test_inactive_author_cannot_post(create, make_user, run_async, status):
    with pytest.raises(errors.AuthorNotActive):
        run_async(create(make_user(status)))


def test_unknown_author_cannot_post(create, run_async):
    with pytest.raises(errors.AuthorNotActive):
        run_async(create(uuid.uuid4()))


def test_can_reply_to_public_post_and_own_private_post(create, make_user, run_async):
    owner, other = make_user(), make_user()
    public = run_async(create(owner)).post
    private = run_async(create(owner, post_user_visibility="private")).post

    assert run_async(create(other, parent_post_id=public.id)).post.parent_post_id == public.id
    assert run_async(create(owner, parent_post_id=private.id)).post.parent_post_id == private.id


def test_cannot_reply_to_hidden_or_missing_parent(create, make_user, sql, run_async):
    owner, other = make_user(), make_user()
    private = run_async(create(owner, post_user_visibility="private")).post
    deleted = run_async(create(owner)).post
    sql("UPDATE domain.posts SET post_status = 'deleted' WHERE id = :p", p=deleted.id)

    for parent_id in (private.id, deleted.id, uuid.uuid4()):
        with pytest.raises(errors.ParentPostNotFound):
            run_async(create(other, parent_post_id=parent_id))


def test_rejects_missing_or_foreign_media_and_stores_nothing(
    create, make_user, make_media, sql, run_async
):
    user, other = make_user(), make_user()
    for media_id in (uuid.uuid4(), make_media(other)):
        with pytest.raises(errors.MediaNotFound):
            run_async(create(user, media_ids=[media_id]))
    assert count_posts(sql, user) == 0


@pytest.mark.parametrize("mimetype", ["image/svg+xml", "text/html", None])
def test_rejects_unsupported_media_type(create, make_user, make_media, run_async, mimetype):
    user = make_user()
    media = make_media(user, mimetype)
    with pytest.raises(errors.UnsupportedMedia):
        run_async(create(user, media_ids=[media]))


def test_media_insert_failure_rolls_back_the_post(create, make_user, make_media, sql, run_async):
    user = make_user()
    media = make_media(user)
    sql("ALTER TABLE domain.post_media ADD CONSTRAINT boom CHECK (false) NOT VALID")
    try:
        with pytest.raises(Exception, match="boom"):
            run_async(create(user, media_ids=[media]))
    finally:
        sql("ALTER TABLE domain.post_media DROP CONSTRAINT boom")
    assert count_posts(sql, user) == 0
