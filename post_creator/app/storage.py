"""Supabase Storage. The only module that talks to it, or uses the service key."""

import logging

import httpx
from pydantic import SecretStr
from storage3.exceptions import StorageApiError
from storage3.utils import StorageException
from supabase import AsyncClient, AsyncClientOptions

from app.errors import AppError

BUCKET = "post_media"
TIMEOUT_SECONDS = 5

logger = logging.getLogger(__name__)


class Storage:
    def __init__(self, project_url: str, service_key: SecretStr) -> None:
        """Set up the client. Nothing is sent until the first call."""
        # Our own HTTP client, to set the timeout and to be able to close it.
        self._http = httpx.AsyncClient(timeout=TIMEOUT_SECONDS)
        client = AsyncClient(
            project_url.rstrip("/"),
            service_key.get_secret_value(),
            AsyncClientOptions(httpx_client=self._http),
        )
        # Only the bucket is kept, so the key cannot be used for anything else.
        self._bucket = client.storage.from_(BUCKET)

    async def create_signed_upload_url(self, path: str) -> tuple[str, str]:
        """Return a URL and token for uploading one new file to this path."""
        # No upsert option, so an existing file can never be overwritten.
        try:
            signed = await self._bucket.create_signed_upload_url(path)
        # Only types and statuses are passed on to the log: messages can quote
        # the key, the token or the whole response.
        except httpx.HTTPError as exc:
            raise _unavailable(type(exc).__name__) from None
        except StorageApiError as exc:
            raise _unavailable(f"status {exc.status}") from None
        # The rest is what the library raises for a reply it cannot read.
        except (
            StorageException,
            AttributeError,
            KeyError,
            TypeError,
            ValueError,
        ) as exc:
            raise _unavailable(f"unusable response, {type(exc).__name__}") from None
        return signed["signed_url"], signed["token"]

    async def close(self) -> None:
        await self._http.aclose()


def _unavailable(cause: str) -> AppError:
    logger.error("Storage unavailable: %s", cause)
    return AppError(
        503, "storage_unavailable", "The service is temporarily unavailable."
    )
