"""Supabase Storage. The only module that talks to it, or uses the service key."""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

import httpx
from pydantic import SecretStr
from storage3.exceptions import StorageApiError
from storage3.utils import StorageException
from supabase import AsyncClient, AsyncClientOptions

from app.core.errors import AppError

BUCKET = "post_media"
TIMEOUT_SECONDS = 5

logger = logging.getLogger(__name__)


def media_path(user_id: UUID, media_id: UUID) -> str:
    """Where a file lives in the bucket.

    Always built here from the caller's own ID, so clients cannot name other paths.
    """
    return f"{user_id}/{media_id}"


def media_id_from_path(path: str) -> UUID:
    """The reverse of media_path."""
    return UUID(path.rpartition("/")[2])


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
        with _reporting_outages():
            signed = await self._bucket.create_signed_upload_url(path)
            return signed["signed_url"], signed["token"]

    async def content_type(self, path: str) -> str | None:
        """The stored content type of a file, or None if there is no such file."""
        with _reporting_outages():
            try:
                info = await self._bucket.info(path)
            except StorageApiError as exc:
                # A missing bucket is also a 404, but with another code.
                if str(exc.status) == "404" and exc.code == "not_found":
                    return None
                raise
            content_type = info["content_type"]
            if not isinstance(content_type, str):
                raise TypeError("content_type is not a string")
            return content_type

    async def close(self) -> None:
        await self._http.aclose()


@contextmanager
def _reporting_outages() -> Iterator[None]:
    """Turn every way a Storage call can fail into a 503."""
    # Only types and statuses are passed on to the log: messages can quote
    # the key, the token or the whole response.
    try:
        yield
    except httpx.HTTPError as exc:
        raise _unavailable(type(exc).__name__) from None
    except StorageApiError as exc:
        raise _unavailable(f"status {exc.status}") from None
    # The rest is what the library, or our reading of its result, raises for a
    # reply that cannot be read.
    except (
        StorageException,
        AttributeError,
        KeyError,
        TypeError,
        ValueError,
    ) as exc:
        raise _unavailable(f"unusable response, {type(exc).__name__}") from None


def _unavailable(cause: str) -> AppError:
    logger.error("Storage unavailable: %s", cause)
    return AppError(
        503, "storage_unavailable", "The service is temporarily unavailable."
    )
