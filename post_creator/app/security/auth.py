"""Authentication: who is calling, and may they use the service?"""

from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.clients.database import get_session
from app.core.errors import AppError
from app.security.signing_keys import SigningKeys, SigningKeysUnavailable
from models import User, UserStatus

ALGORITHMS = ["ES256"]
AUDIENCE = "authenticated"
CLOCK_LEEWAY_SECONDS = 30

_bearer = HTTPBearer(auto_error=False)


def auth_url(project_url: str) -> str:
    """Base URL of Supabase Auth, which is also the issuer of its tokens."""
    return f"{project_url.rstrip('/')}/auth/v1"


def jwks_url(project_url: str) -> str:
    return f"{auth_url(project_url)}/.well-known/jwks.json"


def _unauthorized(code: str, message: str) -> AppError:
    return AppError(401, code, message, headers={"WWW-Authenticate": "Bearer"})


async def _verify_token(token: str, keys: SigningKeys, issuer: str) -> UUID:
    """Return the user ID from a token that Supabase Auth really issued."""
    invalid = _unauthorized("invalid_token", "The access token is invalid or expired.")
    try:
        header = jwt.get_unverified_header(token)
        # Rejected here so that such tokens never cause a key fetch.
        if header.get("alg") not in ALGORITHMS or not header.get("kid"):
            raise invalid

        key = await keys.get(header["kid"])
        if key is None:
            raise invalid

        claims = jwt.decode(
            token,
            key,
            algorithms=ALGORITHMS,
            audience=AUDIENCE,
            issuer=issuer,
            leeway=CLOCK_LEEWAY_SECONDS,
            options={"require": ["exp", "sub", "iss", "aud"]},
        )
        return UUID(claims["sub"])
    except SigningKeysUnavailable:
        raise AppError(
            503, "auth_unavailable", "The service is temporarily unavailable."
        ) from None
    except (jwt.InvalidTokenError, ValueError):
        raise invalid from None


async def get_current_user_id(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> UUID:
    if credentials is None:
        raise _unauthorized("missing_token", "A bearer access token is required.")

    project_url = str(request.app.state.settings.supabase_project_url)
    user_id = await _verify_token(
        credentials.credentials, request.app.state.signing_keys, auth_url(project_url)
    )

    # Ending the transaction here returns the connection before the endpoint runs.
    async with session.begin():
        status = await session.scalar(select(User.status).where(User.id == user_id))

    if status is not UserStatus.ACTIVE:
        raise AppError(403, "user_not_active", "This account cannot use the service.")
    return user_id


CurrentUserId = Annotated[UUID, Depends(get_current_user_id)]
