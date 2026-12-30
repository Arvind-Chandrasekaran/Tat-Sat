"""Creating posts."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    UrlConstraints,
    ValidationInfo,
    field_validator,
)
from pydantic_core import PydanticCustomError, Url
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.security.auth import CurrentUserId
from app.clients.database import get_session
from app.core.errors import AppError
from app.clients.storage import Storage, media_id_from_path, media_path
from models import (
    MediaType,
    Post,
    PostMedia,
    PostMediaStatus,
    PostStatus,
    PostVisibility,
)

MAX_TEXT_LENGTH = 280
MAX_LONG_TEXT_LENGTH = 10_000
MAX_LINK_LENGTH = 2048
MAX_MEDIA = 4

router = APIRouter(prefix="/posts")


# Validation errors must never quote the input: a lone surrogate in a message
# cannot be serialized.
def _check_storable(value: object) -> object:
    """Reject text that Postgres cannot store."""
    if isinstance(value, str):
        if "\x00" in value:
            raise PydanticCustomError("null_character", "Must not contain NUL.")
        if any("\ud800" <= char <= "\udfff" for char in value):
            raise PydanticCustomError("invalid_unicode", "Must be valid Unicode.")
    return value


def _check_link_length(value: Url) -> Url:
    # UrlConstraints' max_length measures the input, which can be much shorter.
    if len(str(value)) > MAX_LINK_LENGTH:
        raise PydanticCustomError("url_too_long", "The link is too long.")
    return value


Storable = BeforeValidator(_check_storable)
# The link is stored in its parsed form, so that what was checked is what is saved.
Link = Annotated[
    Url,
    UrlConstraints(allowed_schemes=["http", "https"], host_required=True),
    Storable,
    AfterValidator(_check_link_length),
]


class NewPost(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    # Lengths are in code points, as Postgres counts them.
    text: Annotated[str, Field(min_length=1, max_length=MAX_TEXT_LENGTH), Storable]
    long_text: (
        Annotated[str, Field(max_length=MAX_LONG_TEXT_LENGTH), Storable] | None
    ) = None
    external_link: Link | None = None
    visibility: PostVisibility
    parent_post_id: UUID | None = None
    media_ids: Annotated[list[UUID], Field(max_length=MAX_MEDIA)] = []

    @field_validator("text")
    @classmethod
    def check_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise PydanticCustomError("blank_text", "Must not be blank.")
        return value

    @field_validator("parent_post_id")
    @classmethod
    def check_not_own_parent(
        cls, value: UUID | None, info: ValidationInfo
    ) -> UUID | None:
        if value is not None and value == info.data.get("id"):
            raise PydanticCustomError("parent_is_self", "A post cannot be its parent.")
        return value

    @field_validator("media_ids")
    @classmethod
    def check_unique(cls, value: list[UUID]) -> list[UUID]:
        if len(set(value)) != len(value):
            raise PydanticCustomError("duplicate_media", "Media IDs must be unique.")
        return value


class CreatedMedia(BaseModel):
    media_id: UUID
    media_type: MediaType
    status: PostMediaStatus


class CreatedPost(BaseModel):
    id: UUID
    created_at: datetime
    text: str
    long_text: str | None
    external_link: str | None
    visibility: PostVisibility
    status: PostStatus
    parent_post_id: UUID | None
    media: list[CreatedMedia]


@router.post("", status_code=201)
async def create_post(
    new: NewPost,
    user_id: CurrentUserId,
    request: Request,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> CreatedPost:
    """Create a post. Sending the same ID again returns the original, with 200.

    No database connection is held while waiting for Storage.
    """
    async with session.begin():
        original = await _find_post(session, new.id, user_id)
        if original is None and new.parent_post_id is not None:
            await _check_parent(session, new.parent_post_id, user_id)

    if original is None:
        media = await _look_up_media(request.app.state.storage, user_id, new.media_ids)
        try:
            async with session.begin():
                return await _insert_post(session, user_id, new, media)
        except IntegrityError as error:
            original = await _recover(session, error, new.id, user_id)

    response.status_code = 200
    return original


async def _find_post(
    session: AsyncSession, post_id: UUID, user_id: UUID
) -> CreatedPost | None:
    """The caller's post with this ID, if there is one. Someone else's is a 409."""
    post = await session.get(Post, post_id)
    if post is None:
        return None
    if post.user_id != user_id:
        raise AppError(409, "post_id_taken", "This post ID is already in use.")

    media = await session.scalars(
        select(PostMedia)
        .where(PostMedia.post_id == post_id)
        .order_by(PostMedia.display_order)
    )
    return _describe(post, media.all())


async def _check_parent(
    session: AsyncSession, parent_id: UUID, user_id: UUID
) -> None:
    parent = await session.get(Post, parent_id)
    if (
        parent is None
        or parent.post_status is not PostStatus.ACTIVE
        or (
            parent.post_user_visibility is not PostVisibility.PUBLIC
            and parent.user_id != user_id
        )
    ):
        raise _parent_not_available()


def _parent_not_available() -> AppError:
    # One answer for every reason, so that private posts are not revealed.
    return AppError(422, "parent_not_available", "The parent post is not available.")


async def _look_up_media(
    storage: Storage, user_id: UUID, media_ids: list[UUID]
) -> list[tuple[str, MediaType]]:
    """The path and type of each uploaded file, in the order given."""
    found = []
    for media_id in media_ids:
        path = media_path(user_id, media_id)
        content_type = await storage.content_type(path)
        if content_type is None:
            raise AppError(
                422, "media_not_found", f"No file was uploaded for media {media_id}."
            )
        found.append((path, _media_type(content_type)))
    return found


def _media_type(content_type: str) -> MediaType:
    main_type = content_type.partition(";")[0].partition("/")[0].strip().lower()
    if main_type in ("image", "video", "audio"):
        return MediaType(main_type)
    return MediaType.UNKNOWN


async def _insert_post(
    session: AsyncSession,
    user_id: UUID,
    new: NewPost,
    media: list[tuple[str, MediaType]],
) -> CreatedPost:
    post = Post(
        id=new.id,
        user_id=user_id,
        text=new.text,
        long_text=new.long_text,
        external_link=None if new.external_link is None else str(new.external_link),
        parent_post_id=new.parent_post_id,
        post_status=PostStatus.ACTIVE,
        post_user_visibility=new.visibility,
    )
    session.add(post)
    # The models have no relationships, so the post must be written before its media.
    await session.flush()

    rows = [
        PostMedia(
            post_id=post.id,
            media_type=media_type,
            storage_path=path,
            display_order=order,
            post_media_status=PostMediaStatus.ACTIVE,
        )
        for order, (path, media_type) in enumerate(media, start=1)
    ]
    session.add_all(rows)
    await session.flush()
    return _describe(post, rows)


async def _recover(
    session: AsyncSession, error: IntegrityError, post_id: UUID, user_id: UUID
) -> CreatedPost:
    """Answer an insert that lost a race. Any other integrity error is re-raised."""
    constraint = error.orig.diag.constraint_name
    if constraint == "posts_parent_post_id_fkey":
        raise _parent_not_available()
    if constraint == "posts_pkey":
        async with session.begin():
            original = await _find_post(session, post_id, user_id)
        if original is not None:
            return original
    raise error


def _describe(post: Post, media: list[PostMedia]) -> CreatedPost:
    return CreatedPost(
        id=post.id,
        created_at=post.created_at,
        text=post.text,
        long_text=post.long_text,
        external_link=post.external_link,
        visibility=post.post_user_visibility,
        status=post.post_status,
        parent_post_id=post.parent_post_id,
        media=[
            CreatedMedia(
                # Not the row's ID: the same file may be used in several posts.
                media_id=media_id_from_path(row.storage_path),
                media_type=row.media_type,
                status=row.post_media_status,
            )
            for row in media
        ],
    )
