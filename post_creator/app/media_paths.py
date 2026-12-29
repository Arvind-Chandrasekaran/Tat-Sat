"""One definition of where a user's media lives, shared by upload signing and post creation."""

from uuid import UUID

BUCKET = "post_media"


def media_path(user_id: UUID, media_id: UUID) -> str:
    return f"{user_id}/{media_id}"


def media_id_from_path(path: str) -> UUID:
    return UUID(path.rsplit("/", 1)[-1])
