"""The HTTP contract. Limits here mirror the database constraints, which stay the final guard."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import (
    AfterValidator, BaseModel, ConfigDict, Field, HttpUrl, UrlConstraints, field_validator,
)

from models import MediaType, PostStatus, PostVisibility

MAX_TEXT, MAX_LONG_TEXT, MAX_MEDIA, MAX_LINK = 280, 10_000, 4, 2048


def _storable_text(value: str) -> str:
    if not value.strip():
        raise ValueError("must not be blank")
    # Postgres cannot store NUL or lone surrogates; reject them here instead of failing on insert.
    if "\x00" in value or any("\ud800" <= char <= "\udfff" for char in value):
        raise ValueError("contains characters that cannot be stored")
    return value


Text = Annotated[str, Field(max_length=MAX_TEXT), AfterValidator(_storable_text)]
LongText = Annotated[str, Field(max_length=MAX_LONG_TEXT), AfterValidator(_storable_text)]


class CreatePostRequest(BaseModel):
    # The author is never read from the body, so unknown fields such as user_id are refused.
    model_config = ConfigDict(extra="forbid", frozen=True)

    text: Text
    long_text: LongText | None = None
    external_link: Annotated[HttpUrl, UrlConstraints(max_length=MAX_LINK)] | None = None
    parent_post_id: UUID | None = None
    post_user_visibility: PostVisibility = PostVisibility.PUBLIC
    media_ids: list[UUID] = Field(default_factory=list, max_length=MAX_MEDIA)

    @field_validator("media_ids")
    @classmethod
    def no_repeats(cls, value: list[UUID]) -> list[UUID]:
        if len(set(value)) != len(value):
            raise ValueError("must not contain repeats")
        return value


class MediaOut(BaseModel):
    media_id: UUID
    media_type: MediaType
    display_order: int


class PostResponse(BaseModel):
    id: UUID
    user_id: UUID
    text: str
    long_text: str | None
    external_link: str | None
    parent_post_id: UUID | None
    post_user_visibility: PostVisibility
    post_status: PostStatus
    created_at: datetime
    media: list[MediaOut]


class UploadUrlsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    count: int = Field(ge=1, le=MAX_MEDIA)


class UploadSlot(BaseModel):
    media_id: UUID
    path: str
    signed_url: str
    token: str


class UploadUrlsResponse(BaseModel):
    uploads: list[UploadSlot]
