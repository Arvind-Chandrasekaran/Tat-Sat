"""HTTP routes: authenticate, rate limit, call the service. No business rules here."""

import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import text

from app import errors
from app.observability import log_failure
from app.schemas import (
    CreatePostRequest, PostResponse, UploadUrlsRequest, UploadUrlsResponse,
)

logger = logging.getLogger("post_creator")
router = APIRouter()
bearer = HTTPBearer(auto_error=False, bearerFormat="JWT")


async def current_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> UUID:
    if credentials is None:
        raise errors.Unauthenticated
    return await request.app.state.deps.verifier.verify(credentials.credentials)


CurrentUser = Annotated[UUID, Depends(current_user)]


@router.post(
    "/v1/posts",
    status_code=201,
    response_model=PostResponse,
    responses={200: {"model": PostResponse, "description": "Retry of an earlier request"}},
)
async def create_post(
    body: CreatePostRequest,
    request: Request,
    response: Response,
    user_id: CurrentUser,
    idempotency_key: Annotated[UUID, Header()],
):
    deps = request.app.state.deps
    await deps.limiter.check("create_post", user_id, deps.post_limit_per_minute)
    result = await deps.posts.create_post(user_id, idempotency_key, body)
    if not result.created:
        response.status_code = 200
    logger.info(
        "post_created" if result.created else "post_replayed",
        extra={"user_id": user_id, "post_id": result.post.id},
    )
    return result.post


@router.post("/v1/media/upload-urls", status_code=201, response_model=UploadUrlsResponse)
async def create_upload_urls(body: UploadUrlsRequest, request: Request, user_id: CurrentUser):
    deps = request.app.state.deps
    await deps.limiter.check("upload_urls", user_id, deps.upload_limit_per_minute)
    await deps.posts.require_active_author(user_id)
    return UploadUrlsResponse(uploads=await deps.signer.create_slots(user_id, body.count))


@router.get("/health/live")
async def live():
    return {"status": "ok"}


@router.get("/health/ready")
async def ready(request: Request):
    try:
        async with request.app.state.deps.sessions() as session:
            await session.execute(text("SELECT 1"))
    except Exception as exc:
        log_failure(exc)
        raise errors.DependencyUnavailable from exc
    return {"status": "ok"}
