"""FastAPI security dependencies for authentication and authorization."""

from __future__ import annotations

from datetime import datetime, timezone
import logging
import secrets
from typing import Optional

from fastapi import Depends, Header, HTTPException, Request, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

from auth.jwt_handler import decode_jwt, TokenExpiredError, TokenInvalidError
from app.models.user import User, UserRole
from app.services.user_service import get_user_by_id

from sqlalchemy.ext.asyncio import AsyncSession
from app.db.session import get_session
from app.services.cache_service import cache_service
from app.core import cache_config
from app.core.config import settings
from app.utils.lru_cache import LocalLRUCache

logger = logging.getLogger(__name__)

# In-process cache for user profiles — TTL matches Redis profile TTL so a
# disabled account is always evicted within cache_ttl_user_profile seconds.
user_lru_cache = LocalLRUCache(maxsize=1000, ttl=float(settings.cache_ttl_user_profile))

# HTTPBearer with auto_error=False to allow guest access
security = HTTPBearer(auto_error=False)


def match_cli_api_key(raw_key: Optional[str]) -> Optional[str]:
    """Match X-Kitabim-CLI-Key against configured worker_name:secret pairs in constant time."""
    if not isinstance(raw_key, str):
        return None
    candidate = raw_key.strip()
    if not candidate:
        return None
    pairs = settings.cli_api_key_pairs
    if not pairs:
        return None

    matched_worker: Optional[str] = None
    for worker_name, expected_secret in pairs:
        if secrets.compare_digest(candidate, expected_secret):
            matched_worker = worker_name
    return matched_worker


def is_staff_or_cli_request(request: Request) -> bool:
    """Return True if the request carries a valid CLI worker key or staff (admin/editor) Bearer JWT."""
    if match_cli_api_key(request.headers.get("X-Kitabim-CLI-Key")):
        return True
    auth_header = request.headers.get("Authorization") or ""
    if auth_header.startswith("Bearer "):
        token = auth_header.removeprefix("Bearer ").strip()
        if token:
            try:
                payload = decode_jwt(token, expected_type="access")
                if payload.get("role") in ("admin", "editor"):
                    return True
            except (TokenExpiredError, TokenInvalidError):
                return False
    return False


async def get_current_user_optional(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
    db: AsyncSession = Depends(get_session),
    x_cli_key: Optional[str] = Header(None, alias="X-Kitabim-CLI-Key"),
) -> Optional[User]:
    """
    Get the current user if a valid token or named CLI worker key is provided.

    Returns None only when no credentials are provided (guest access).
    Raises HTTPException if credentials are provided but invalid.
    """
    if not credentials:
        if isinstance(x_cli_key, str) and x_cli_key.strip():
            worker_name = match_cli_api_key(x_cli_key)
            if not worker_name:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Invalid CLI API key",
                )
            now = datetime.now(timezone.utc)
            return User(
                id=f"cli:{worker_name}",
                email=f"{worker_name}@cli.kitabim.local",
                display_name=worker_name,
                role=UserRole.ADMIN,
                provider="cli",
                provider_id=worker_name,
                created_at=now,
                updated_at=now,
                is_active=True,
            )
        return None

    try:
        payload = decode_jwt(credentials.credentials, expected_type="access")
        user_id = payload["sub"]

        # 1. Local LRU Cache Lookup (in-process)
        cached_user = user_lru_cache.get(user_id)
        if cached_user is not None:
            if not cached_user.is_active:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="User account is disabled",
                    headers={"WWW-Authenticate": "Bearer"},
                )
            return cached_user

        # 2. Redis Cache Lookup
        cache_key = cache_config.KEY_USER.format(user_id=user_id)
        cached_user_data = await cache_service.get(cache_key)
        if cached_user_data:
            user = User.model_validate(cached_user_data)
            user_lru_cache.set(user_id, user)
            if not user.is_active:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="User account is disabled",
                    headers={"WWW-Authenticate": "Bearer"},
                )
            return user

        # 3. DB Fetch
        user = await get_user_by_id(db, user_id)

        if not user:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User not found",
                headers={"WWW-Authenticate": "Bearer"},
            )

        # Cache User Result
        await cache_service.set(
            cache_key, user.model_dump(mode="json"), ttl=settings.cache_ttl_user_profile
        )
        user_lru_cache.set(user_id, user)

        if not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User account is disabled",
                headers={"WWW-Authenticate": "Bearer"},
            )

        return user

    except TokenExpiredError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has expired",
            headers={"WWW-Authenticate": "Bearer"},
        )
    except TokenInvalidError as e:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(e),
            headers={"WWW-Authenticate": "Bearer"},
        )


async def get_current_user(
    user: Optional[User] = Depends(get_current_user_optional),
) -> User:
    """
    Require an authenticated user.

    Args:
        user: User from get_current_user_optional dependency.

    Returns:
        The authenticated User.

    Raises:
        HTTPException 401: If no user is authenticated.
    """
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def require_role(*allowed_roles: UserRole):
    """
    Dependency factory for role-based access control.

    Creates a dependency that requires the authenticated user
    to have one of the specified roles.

    Args:
        *allowed_roles: One or more UserRole values that are permitted.

    Returns:
        A FastAPI dependency function.

    Example:
        @router.delete("/books/{id}", dependencies=[Depends(require_role(UserRole.ADMIN))])
        async def delete_book(id: str):
            ...
    """

    async def role_checker(user: User = Depends(get_current_user)) -> User:
        if user.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Insufficient permissions. Required roles: {[r.value for r in allowed_roles]}",
            )
        return user

    return role_checker


# Convenience dependencies for common role requirements
require_admin = require_role(UserRole.ADMIN)
require_editor = require_role(UserRole.ADMIN, UserRole.EDITOR)
require_reader = require_role(UserRole.ADMIN, UserRole.EDITOR, UserRole.READER)
