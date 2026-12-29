"""The rules for creating a post. One request is one database transaction."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from uuid import UUID, uuid5

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import errors
from app.media_paths import media_path
from app.repository import PostRepository
from app.schemas import CreatePostRequest, MediaOut, PostResponse
from models import MediaType, PostMediaStatus, PostStatus

# Never change this: post ids, and therefore retry safety, are derived from it.
POST_ID_NAMESPACE = UUID("8f0d0f3e-6c1b-4f2a-9a3e-2b7c5d1e4a90")

# An allow list. SVG and HTML are left out because a browser can run scripts in them.
ALLOWED_MEDIA = {
    "image/jpeg": MediaType.IMAGE, "image/png": MediaType.IMAGE,
    "image/gif": MediaType.IMAGE, "image/webp": MediaType.IMAGE,
    "video/mp4": MediaType.VIDEO, "video/webm": MediaType.VIDEO,
    "video/quicktime": MediaType.VIDEO,
    "audio/mpeg": MediaType.AUDIO, "audio/mp4": MediaType.AUDIO,
    "audio/ogg": MediaType.AUDIO, "audio/wav": MediaType.AUDIO, "audio/webm": MediaType.AUDIO,
}


@dataclass(frozen=True)
class CreatePostResult:
    post: PostResponse
    created: bool  # False when this was a retry of an earlier request


class PostService:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]):
        self._sessions = sessions

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[PostRepository]:
        async with self._sessions() as session, session.begin():
            repository = PostRepository(session)
            await repository.limit_statement_time()
            yield repository

    async def require_active_author(self, user_id: UUID) -> None:
        async with self._transaction() as repository:
            if not await repository.is_active_user(user_id):
                raise errors.AuthorNotActive

    async def create_post(
        self, user_id: UUID, idempotency_key: UUID, request: CreatePostRequest
    ) -> CreatePostResult:
        # The same user and key always give the same id, so the primary key stops duplicates.
        post_id = uuid5(POST_ID_NAMESPACE, f"{user_id}:{idempotency_key}")

        async with self._transaction() as repository:
            if not await repository.is_active_user(user_id):
                raise errors.AuthorNotActive

            # Checked first: a retry must succeed even if the parent was deleted meanwhile.
            if existing := await repository.find_post(post_id):
                return self._replay(existing, request)

            if request.parent_post_id and not await repository.can_reply_to(
                request.parent_post_id, user_id
            ):
                raise errors.ParentPostNotFound

            media = await self._verify_media(repository, user_id, request.media_ids)
            values = {
                "id": post_id,
                "user_id": user_id,
                "text": request.text,
                "long_text": request.long_text,
                "external_link": str(request.external_link) if request.external_link else None,
                "parent_post_id": request.parent_post_id,
                "post_user_visibility": request.post_user_visibility,
                "post_status": PostStatus.ACTIVE,
            }
            created_at = await repository.insert_post(values)
            if created_at is None:  # a concurrent retry committed first
                return self._replay(await repository.find_post(post_id), request)

            if media:
                await repository.insert_media(
                    [
                        {
                            "post_id": post_id,
                            "storage_path": media_path(user_id, item.media_id),
                            "media_type": item.media_type,
                            "display_order": item.display_order,
                            "post_media_status": PostMediaStatus.ACTIVE,
                        }
                        for item in media
                    ]
                )

        # Reached only after the transaction committed.
        return CreatePostResult(
            PostResponse(**values, created_at=created_at, media=media), created=True
        )

    @staticmethod
    async def _verify_media(
        repository: PostRepository, user_id: UUID, media_ids: list[UUID]
    ) -> list[MediaOut]:
        if not media_ids:
            return []
        # Paths are built from the authenticated user, so nobody can attach another user's file.
        paths = [media_path(user_id, media_id) for media_id in media_ids]
        uploaded = await repository.uploaded_mime_types(paths)

        media = []
        for order, (media_id, path) in enumerate(zip(media_ids, paths), start=1):
            if path not in uploaded:
                raise errors.MediaNotFound
            media_type = ALLOWED_MEDIA.get(uploaded[path])
            if media_type is None:
                raise errors.UnsupportedMedia
            media.append(MediaOut(media_id=media_id, media_type=media_type, display_order=order))
        return media

    @staticmethod
    def _replay(existing: PostResponse, request: CreatePostRequest) -> CreatePostResult:
        link = str(request.external_link) if request.external_link else None
        same = (
            existing.text == request.text
            and existing.long_text == request.long_text
            and existing.external_link == link
            and existing.parent_post_id == request.parent_post_id
            and existing.post_user_visibility == request.post_user_visibility
            and [item.media_id for item in existing.media] == request.media_ids
        )
        if not same:
            raise errors.IdempotencyConflict
        return CreatePostResult(existing, created=False)
