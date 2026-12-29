"""SQL only. Business rules belong in service.py. The caller owns the transaction."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import column, or_, select, table, text
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.media_paths import BUCKET, media_id_from_path
from app.schemas import MediaOut, PostResponse
from models import Post, PostMedia, PostStatus, PostVisibility, User, UserStatus

STATEMENT_TIMEOUT = "5s"

# Owned by Supabase, so it is described here and not in models.py. Read only.
storage_objects = table(
    "objects", column("bucket_id"), column("name"), column("metadata", JSONB), schema="storage"
)


class PostRepository:
    def __init__(self, session: AsyncSession):
        self._session = session

    async def limit_statement_time(self) -> None:
        # Set per transaction, so it also holds behind a connection pooler.
        await self._session.execute(text(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'"))

    async def is_active_user(self, user_id: UUID) -> bool:
        status = await self._session.scalar(select(User.status).where(User.id == user_id))
        return status == UserStatus.ACTIVE

    async def can_reply_to(self, parent_id: UUID, user_id: UUID) -> bool:
        query = select(Post.id).where(
            Post.id == parent_id,
            Post.post_status == PostStatus.ACTIVE,
            or_(Post.post_user_visibility == PostVisibility.PUBLIC, Post.user_id == user_id),
        )
        return await self._session.scalar(query) is not None

    async def uploaded_mime_types(self, paths: list[str]) -> dict[str, str | None]:
        query = select(
            storage_objects.c.name, storage_objects.c.metadata["mimetype"].astext
        ).where(storage_objects.c.bucket_id == BUCKET, storage_objects.c.name.in_(paths))
        return {name: mime for name, mime in await self._session.execute(query)}

    async def insert_post(self, values: dict) -> datetime | None:
        """Returns the creation time, or None if a post with this id already exists."""
        statement = (
            insert(Post)
            .values(**values)
            .on_conflict_do_nothing(index_elements=[Post.id])
            .returning(Post.created_at)
        )
        return await self._session.scalar(statement)

    async def insert_media(self, rows: list[dict]) -> None:
        await self._session.execute(insert(PostMedia), rows)

    async def find_post(self, post_id: UUID) -> PostResponse | None:
        post = await self._session.get(Post, post_id)
        if post is None:
            return None
        media = await self._session.scalars(
            select(PostMedia).where(PostMedia.post_id == post_id).order_by(PostMedia.display_order)
        )
        return PostResponse(
            id=post.id,
            user_id=post.user_id,
            text=post.text,
            long_text=post.long_text,
            external_link=post.external_link,
            parent_post_id=post.parent_post_id,
            post_user_visibility=post.post_user_visibility,
            post_status=post.post_status,
            created_at=post.created_at,
            media=[
                MediaOut(
                    media_id=media_id_from_path(row.storage_path),
                    media_type=row.media_type,
                    display_order=row.display_order,
                )
                for row in media
            ],
        )
