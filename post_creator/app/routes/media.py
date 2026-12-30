"""Media uploads. Files go straight from the client to Storage."""

from uuid import UUID, uuid4

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from app.clients.storage import media_path
from app.security.auth import CurrentUserId

router = APIRouter(prefix="/media")


class UploadUrl(BaseModel):
    media_id: UUID
    upload_url: str
    token: str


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
