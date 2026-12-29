"""Signed upload URLs, so media goes straight from the client to Supabase Storage."""

import asyncio
import logging
from typing import Any
from uuid import UUID, uuid4

import httpx
from storage3 import AsyncStorageClient

from app import errors
from app.media_paths import BUCKET, media_path
from app.schemas import UploadSlot

logger = logging.getLogger("post_creator")

ATTEMPTS, TIMEOUT_SECONDS = 3, 5


def supabase_bucket(project_url: str, service_key: str, http_client: httpx.AsyncClient) -> Any:
    headers = {"apikey": service_key, "Authorization": f"Bearer {service_key}"}
    client = AsyncStorageClient(f"{project_url}/storage/v1", headers, http_client=http_client)
    return client.from_(BUCKET)


class UploadSigner:
    def __init__(self, bucket: Any, retry_delay: float = 0.2):
        self._bucket = bucket
        self._retry_delay = retry_delay

    async def create_slots(self, user_id: UUID, count: int) -> list[UploadSlot]:
        return list(await asyncio.gather(*(self._create_slot(user_id) for _ in range(count))))

    async def _create_slot(self, user_id: UUID) -> UploadSlot:
        media_id = uuid4()
        path = media_path(user_id, media_id)
        for attempt in range(1, ATTEMPTS + 1):
            try:
                signed = await asyncio.wait_for(
                    self._bucket.create_signed_upload_url(path), TIMEOUT_SECONDS
                )
                return UploadSlot(
                    media_id=media_id,
                    path=path,
                    signed_url=signed["signed_url"],
                    token=signed["token"],
                )
            except Exception as exc:  # external call: any failure means "storage unavailable"
                logger.warning(
                    "storage_sign_failed",
                    extra={"attempt": attempt, "error_type": type(exc).__name__},
                )
                if attempt == ATTEMPTS:
                    raise errors.DependencyUnavailable from exc
                await asyncio.sleep(self._retry_delay * 2 ** (attempt - 1))
