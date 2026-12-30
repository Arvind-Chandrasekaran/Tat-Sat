"""What the database itself guarantees: media positions and the limits of the service's role."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import insert, select, text
from sqlalchemy.exc import IntegrityError, ProgrammingError

from conftest import alembic, set_service_password
from models import MediaType, Post, PostMedia, PostMediaStatus, PostStatus, PostVisibility, User


@pytest.fixture
def user_id(owner) -> UUID:
    user_id = uuid4()
    with owner.begin() as connection:
        connection.execute(
            text("INSERT INTO auth.users (id, email) VALUES (:id, 'ana@example.com')"),
            {"id": user_id},
        )
    return user_id


def add_post(connection, user_id: UUID) -> UUID:
    return connection.scalar(
        insert(Post)
        .values(
            user_id=user_id,
            text="hello",
            post_status=PostStatus.ACTIVE,
            post_user_visibility=PostVisibility.PRIVATE,
        )
        .returning(Post.id)
    )


def add_media(connection, post_id: UUID, path: str, order: int) -> None:
    connection.execute(
        insert(PostMedia).values(
            post_id=post_id,
            storage_path=path,
            display_order=order,
            media_type=MediaType.IMAGE,
            post_media_status=PostMediaStatus.ACTIVE,
        )
    )


def test_service_can_add_and_read_posts_and_media(service, user_id):
    with service.begin() as connection:
        post_id = add_post(connection, user_id)
        add_media(connection, post_id, "a", 1)
        add_media(connection, post_id, "b", 2)

    with service.connect() as connection:
        assert connection.scalar(select(User.id)) == user_id
        assert connection.scalar(select(Post.id)) == post_id
        assert len(connection.execute(select(PostMedia.id)).all()) == 2


def test_two_media_in_one_post_cannot_share_a_position(service, user_id):
    with pytest.raises(IntegrityError, match="post_media_post_id_display_order_key"):
        with service.begin() as connection:
            post_id = add_post(connection, user_id)
            add_media(connection, post_id, "a", 1)
            add_media(connection, post_id, "b", 1)


def test_one_file_can_belong_to_several_posts(service, user_id):
    with service.begin() as connection:
        for _ in range(2):
            add_media(connection, add_post(connection, user_id), "same-file", 1)


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE domain.posts SET text = 'changed'",
        "DELETE FROM domain.posts",
        "UPDATE domain.post_media SET display_order = 2",
        "DELETE FROM domain.post_media",
        "INSERT INTO domain.users (id, username) VALUES (gen_random_uuid(), 'x')",
        "UPDATE domain.users SET status = 'deleted'",
        "DELETE FROM domain.users",
        "SELECT * FROM domain.post_links",
        "SELECT * FROM auth.users",
        "SELECT * FROM storage.objects",
        "TRUNCATE domain.post_media",
        "DROP TABLE domain.post_media",
        "CREATE TABLE domain.extra (id int)",
    ],
)
def test_service_is_refused_everything_else(service, statement):
    with pytest.raises(ProgrammingError, match="permission denied|must be owner"):
        with service.begin() as connection:
            connection.execute(text(statement))


def test_service_queries_are_cut_off_after_five_seconds(service):
    with service.connect() as connection:
        assert connection.scalar(text("SHOW statement_timeout")) == "5s"


def test_migration_can_be_undone_and_reapplied(owner):
    try:
        alembic("downgrade", "8c376cdf45cd")
        with owner.connect() as connection:
            role = "SELECT count(*) FROM pg_roles WHERE rolname = 'post_creator'"
            assert connection.scalar(text(role)) == 0
    finally:
        alembic("upgrade", "head")
        set_service_password()


def test_models_match_the_migrations(owner):
    alembic("check")
