"""JWT token creation and validation."""

from __future__ import annotations

import string
import uuid
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict

import jwt
from jwt import PyJWTError as JWTError, ExpiredSignatureError

from app.core.config import settings
from app.models.user import User

logger = logging.getLogger(__name__)

# Allowed symmetric HMAC algorithms (immune to Shor's algorithm; compact for <4KB cookies)
ALLOWED_HMAC_JWT_ALGORITHMS: tuple[str, ...] = ("HS256", "HS384", "HS512")


class TokenError(Exception):
    """Base exception for token-related errors."""

    pass


class TokenExpiredError(TokenError):
    """Raised when a token has expired."""

    pass


class TokenInvalidError(TokenError):
    """Raised when a token is invalid."""

    pass


def create_access_token(user: User) -> str:
    """
    Create a short-lived access token for API authentication.

    Args:
        user: The user to create a token for.

    Returns:
        Encoded JWT access token string.
    """
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user.id,
        "email": user.email,
        "role": user.role.value if hasattr(user.role, "value") else user.role,
        "display_name": user.display_name,
        "jti": str(uuid.uuid4()),
        "type": "access",
        "iat": now,
        "exp": now + timedelta(minutes=settings.jwt_access_token_expire_minutes),
    }
    active_secret = settings.jwt_secrets.get(settings.jwt_active_kid)
    if not active_secret:
        raise RuntimeError(
            f"JWT active secret for kid '{settings.jwt_active_kid}' is not configured"
        )
    return jwt.encode(
        payload,
        active_secret,
        algorithm=settings.jwt_algorithm,
        headers={"kid": settings.jwt_active_kid},
    )


def create_refresh_token(user: User) -> tuple[str, str]:
    """
    Create a long-lived refresh token for session management.

    Args:
        user: The user to create a token for.

    Returns:
        Tuple of (encoded JWT refresh token string, jti for storage).
    """
    now = datetime.now(timezone.utc)
    jti = str(uuid.uuid4())
    payload = {
        "sub": user.id,
        "jti": jti,
        "type": "refresh",
        "iat": now,
        "exp": now + timedelta(days=settings.jwt_refresh_token_expire_days),
    }
    active_secret = settings.jwt_secrets.get(settings.jwt_active_kid)
    if not active_secret:
        raise RuntimeError(
            f"JWT active secret for kid '{settings.jwt_active_kid}' is not configured"
        )
    token = jwt.encode(
        payload,
        active_secret,
        algorithm=settings.jwt_algorithm,
        headers={"kid": settings.jwt_active_kid},
    )
    return token, jti


def create_download_token(user: User, book_id: str, expire_seconds: int = 120) -> str:
    """
    Create a short-lived download token for authenticating file downloads.

    Args:
        user: The user requesting the download.
        book_id: The ID of the book being downloaded.
        expire_seconds: Token lifetime in seconds (default 120s).

    Returns:
        Encoded JWT download token string.
    """
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user.id,
        "book_id": book_id,
        "role": user.role.value if hasattr(user.role, "value") else str(user.role),
        "type": "download",
        "iat": now,
        "exp": now + timedelta(seconds=expire_seconds),
    }
    active_secret = settings.jwt_secrets.get(settings.jwt_active_kid)
    if not active_secret:
        raise RuntimeError(
            f"JWT active secret for kid '{settings.jwt_active_kid}' is not configured"
        )
    return jwt.encode(
        payload,
        active_secret,
        algorithm=settings.jwt_algorithm,
        headers={"kid": settings.jwt_active_kid},
    )


def create_client_attest_token(
    key_id: str,
    *,
    client: str = "ios",
    expire_minutes: int | None = None,
) -> tuple[str, int]:
    """Create a short-lived client attestation JWT (X-Kitabim-Client-Token)."""
    now = datetime.now(timezone.utc)
    ttl_minutes = (
        expire_minutes
        if expire_minutes is not None
        else max(1, int(settings.client_attest_token_expire_minutes))
    )
    expires_in = ttl_minutes * 60
    payload = {
        "sub": key_id,
        "client": client,
        "jti": str(uuid.uuid4()),
        "type": "client_attest",
        "iat": now,
        "exp": now + timedelta(seconds=expires_in),
    }
    active_secret = settings.jwt_secrets.get(settings.jwt_active_kid)
    if not active_secret:
        raise RuntimeError(
            f"JWT active secret for kid '{settings.jwt_active_kid}' is not configured"
        )
    token = jwt.encode(
        payload,
        active_secret,
        algorithm=settings.jwt_algorithm,
        headers={"kid": settings.jwt_active_kid},
    )
    return token, expires_in


def create_web_clearance_token(
    hostname: str,
    *,
    expire_hours: int = 24,
) -> tuple[str, int]:
    """Create a signed HttpOnly web clearance JWT after Cloudflare Turnstile verification."""
    now = datetime.now(timezone.utc)
    expires_in = max(300, int(expire_hours * 3600))
    payload = {
        "sub": f"web:{hostname}",
        "hostname": hostname,
        "client": "web",
        "jti": str(uuid.uuid4()),
        "type": "web_clearance",
        "iat": now,
        "exp": now + timedelta(seconds=expires_in),
    }
    active_secret = settings.jwt_secrets.get(settings.jwt_active_kid)
    if not active_secret:
        raise RuntimeError(
            f"JWT active secret for kid '{settings.jwt_active_kid}' is not configured"
        )
    token = jwt.encode(
        payload,
        active_secret,
        algorithm=settings.jwt_algorithm,
        headers={"kid": settings.jwt_active_kid},
    )
    return token, expires_in


def get_allowed_jwt_algorithms() -> list[str]:
    """Return validated symmetric HMAC algorithms allowed when decoding JWTs."""
    configured = settings.allowed_jwt_algorithms or (settings.jwt_algorithm,)
    return [alg for alg in configured if alg in ALLOWED_HMAC_JWT_ALGORITHMS] or [
        settings.jwt_algorithm
    ]


def decode_jwt(token: str, expected_type: str = "access") -> Dict[str, Any]:
    """
    Decode and validate a JWT token.

    Args:
        token: The JWT token string to decode.
        expected_type: Expected token type ("access" or "refresh").

    Returns:
        Decoded token payload as a dictionary.

    Raises:
        TokenExpiredError: If the token has expired.
        TokenInvalidError: If the token is invalid or wrong type.
    """
    try:
        header = jwt.get_unverified_header(token)
        kid = header.get("kid", "v1")
    except JWTError as e:
        raise TokenInvalidError(f"Invalid token header: {e}")

    secret = settings.jwt_secrets.get(kid)
    if not secret:
        raise TokenInvalidError(
            f"JWT signature verification failed: unknown kid '{kid}'"
        )

    allowed_algs = get_allowed_jwt_algorithms()

    try:
        payload = jwt.decode(
            token,
            secret,
            algorithms=allowed_algs,
        )

        # Validate token type
        if payload.get("type") != expected_type:
            raise TokenInvalidError(
                f"Expected {expected_type} token, got {payload.get('type')}"
            )

        return payload

    except ExpiredSignatureError:
        raise TokenExpiredError("Token has expired")
    except JWTError as e:
        logger.warning(f"JWT decode error: {e}")
        raise TokenInvalidError(f"Invalid token: {e}")


def validate_jwt_secret() -> None:
    """
    Validate that all configured JWT secret keys are configured properly.
    Should be called at application startup.

    Raises:
        ValueError: If any key is missing, uses an unsupported algorithm, or has <256-bit entropy.
    """
    if settings.jwt_algorithm not in ALLOWED_HMAC_JWT_ALGORITHMS:
        raise ValueError(
            f"Unsupported JWT_ALGORITHM '{settings.jwt_algorithm}'; "
            f"must be one of {ALLOWED_HMAC_JWT_ALGORITHMS}"
        )

    configured_allowed = settings.allowed_jwt_algorithms or ()
    invalid_allowed = [
        alg for alg in configured_allowed if alg not in ALLOWED_HMAC_JWT_ALGORITHMS
    ]
    if not configured_allowed or invalid_allowed:
        raise ValueError(
            f"Unsupported JWT_ALLOWED_ALGORITHMS {configured_allowed}; "
            f"must be a non-empty subset of {ALLOWED_HMAC_JWT_ALGORITHMS}"
        )
    if settings.jwt_algorithm not in configured_allowed:
        raise ValueError(
            f"JWT_ALGORITHM '{settings.jwt_algorithm}' must be included in "
            f"JWT_ALLOWED_ALGORITHMS {configured_allowed}"
        )

    secrets_map = settings.jwt_secrets
    if not secrets_map:
        raise ValueError("No JWT secret keys configured")

    hex_chars = frozenset(string.hexdigits)
    for kid, secret in secrets_map.items():
        if not secret:
            raise ValueError(f"JWT secret for kid '{kid}' is empty")
        if len(secret) < 32:
            raise ValueError(
                f"JWT secret for kid '{kid}' must be at least 32 characters (256 bits)"
            )
        # A 32..63 char pure hex string carries <256 bits of entropy (<128-bit security under Grover's algorithm)
        if len(secret) < 64 and all(ch in hex_chars for ch in secret):
            raise ValueError(
                f"Hex-encoded JWT secret for kid '{kid}' must be at least 64 hex characters (256 bits entropy)"
            )

    logger.info(
        f"JWT secrets validated successfully (loaded {len(secrets_map)} key(s), alg={settings.jwt_algorithm})"
    )
