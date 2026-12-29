"""Fixed window counters in Redis, shared by every replica."""

import logging
import time
from uuid import UUID

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app import errors

logger = logging.getLogger("post_creator")


class RateLimiter:
    def __init__(self, redis: Redis):
        self._redis = redis

    async def check(self, scope: str, user_id: UUID, limit: int, window: int = 60) -> None:
        now = int(time.time())
        key = f"rate:{scope}:{user_id}:{now // window}"
        try:
            async with self._redis.pipeline(transaction=True) as pipe:
                pipe.incr(key)
                pipe.expire(key, window)
                count, _ = await pipe.execute()
        except (RedisError, OSError) as exc:
            # Fail open: losing Redis must not stop people from posting.
            logger.warning("rate_limit_unavailable", extra={"error_type": type(exc).__name__})
            return
        if count > limit:
            raise errors.RateLimited(retry_after=window - now % window)
