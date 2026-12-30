"""Cache of the public keys that Supabase Auth signs access tokens with."""

import asyncio
import logging
from time import monotonic

from jwt import PyJWK, PyJWKClient, PyJWTError

FETCH_TIMEOUT_SECONDS = 3
# Keys older than this are fetched again, so that revoked keys are dropped.
LIFESPAN_SECONDS = 600
# Least time between two fetches, whether or not the first one worked. Without it,
# tokens with made-up key IDs, or an outage, would cause a fetch on every request.
COOLDOWN_SECONDS = 10

logger = logging.getLogger(__name__)


class SigningKeysUnavailable(Exception):
    """The key is not cached and the key list cannot be fetched."""


class SigningKeys:
    """PyJWKClient downloads and parses the keys; the caching is done here.

    Its own cache discards good keys when a refresh fails, and only limits refreshes
    after a successful fetch.
    """

    def __init__(self, jwks_url: str) -> None:
        self._client = PyJWKClient(
            jwks_url, cache_jwk_set=False, timeout=FETCH_TIMEOUT_SECONDS
        )
        self._keys: dict[str, PyJWK] = {}
        self._fetched_at = float("-inf")
        self._attempted_at = float("-inf")
        self._last_attempt_failed = False
        self._lock = asyncio.Lock()

    async def get(self, key_id: str) -> PyJWK | None:
        """Return the key with this ID, or None if Supabase has no such key."""
        key = self._keys.get(key_id)
        is_fresh = monotonic() - self._fetched_at < LIFESPAN_SECONDS
        # While another request is refreshing, an old key is better than waiting.
        if key and (is_fresh or self._lock.locked()):
            return key

        async with self._lock:
            if monotonic() - self._attempted_at >= COOLDOWN_SECONDS:
                await self._refresh()

        # After a failed refresh the old keys stay in use.
        key = self._keys.get(key_id)
        if key is None and self._last_attempt_failed:
            raise SigningKeysUnavailable
        return key

    async def _refresh(self) -> None:
        self._attempted_at = monotonic()
        self._last_attempt_failed = True
        try:
            # The download blocks, so it runs in a thread.
            keys = await asyncio.to_thread(self._client.get_signing_keys)
        # OSError and ValueError: PyJWT lets some read and JSON errors through.
        except (PyJWTError, OSError, ValueError) as exc:
            logger.warning("Could not fetch the token signing keys: %s", exc)
            return
        self._keys = {key.key_id: key for key in keys}
        self._fetched_at = monotonic()
        self._last_attempt_failed = False
