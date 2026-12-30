"""Media uploads. Files go straight from the client to Storage."""

from uuid import UUID, uuid4

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from app.security.auth import CurrentUserId

router = APIRouter(prefix="/media")


class UploadUrl(BaseModel):
    media_id: UUID
    upload_url: str
    token: str


def media_path(user_id: UUID, media_id: UUID) -> str:
    """Where a file lives in the bucket.

    Always built here from the caller's own ID, so clients cannot name other paths.
    """
    return f"{user_id}/{media_id}"


def media_id_from_path(path: str) -> UUID:
    """The reverse of media_path."""
    return UUID(path.rpartition("/")[2])


@router.post("/upload-url", status_code=201)
async def create_upload_url(
    user_id: CurrentUserId, request: Request, response: Response
) -> UploadUrl:
    media_id = uuid4()
    url, token = await request.app.state.storage.create_signed_upload_url(
        media_path(user_id, media_id)
    )
    # The token lets its holder upload, so nothing may keep a copy.
    response.headers["Cache-Control"] = "no-store"
    return UploadUrl(media_id=media_id, upload_url=url, token=token)
