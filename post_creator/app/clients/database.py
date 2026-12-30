"""Database engine and the per-request session."""

import logging
from collections.abc import AsyncIterator

from fastapi import Request
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from app.core.config import Settings
from app.core.errors import AppError

# The Supabase session pooler gives each connection a slot of its own, and slots are few.
POOL_SIZE = 5
POOL_TIMEOUT_SECONDS = 5
CONNECT_TIMEOUT_SECONDS = 5
# Gives up on a connection whose network has silently gone away.
TCP_USER_TIMEOUT_MS = 10_000

logger = logging.getLogger(__name__)


def create_engine(settings: Settings) -> AsyncEngine:
    """Build the engine. No connection is opened until the first query."""
    url = make_url(settings.database_url.get_secret_value())
    return create_async_engine(
        url.set(drivername="postgresql+psycopg"),
        pool_size=POOL_SIZE,
        max_overflow=0,
        pool_timeout=POOL_TIMEOUT_SECONDS,
        pool_pre_ping=True,
        connect_args={
            "connect_timeout": CONNECT_TIMEOUT_SECONDS,
            "tcp_user_timeout": TCP_USER_TIMEOUT_MS,
        },
        hide_parameters=True,
    )


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Yield the request's session. Database outages become a 503.

    A connection is taken at the first query and held until the transaction ends, so
    wrap queries in `async with session.begin():`. Closing rolls back anything left.
    """
    async with request.app.state.sessions() as session:
        try:
            yield session
        except (DBAPIError, PoolTimeoutError) as exc:
            # OperationalError covers failed connections and statement timeouts.
            # Anything else, such as bad SQL, is a bug and stays a 500.
            if isinstance(exc, DBAPIError) and not (
                isinstance(exc, OperationalError) or exc.connection_invalidated
            ):
                raise
            # Only the error's type: driver messages can quote connection details.
            cause = getattr(exc, "orig", None) or exc
            logger.error("Database unavailable: %s", type(cause).__name__)
            raise AppError(
                503, "database_unavailable", "The service is temporarily unavailable."
            ) from None
