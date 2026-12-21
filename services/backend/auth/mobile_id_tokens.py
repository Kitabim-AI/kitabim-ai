"""Native mobile OAuth ID-token verification for Sign in with Apple and Google iOS SDK."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import logging
from typing import Optional

import jwt
from jwt import PyJWKClient, PyJWTError

from app.core.config import settings

logger = logging.getLogger("app.auth.mobile")

GOOGLE_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
APPLE_JWKS_URL = "https://appleid.apple.com/auth/keys"
ALLOWED_OIDC_ALGORITHMS: frozenset[str] = frozenset(
    {"RS256", "RS384", "RS512", "ES256", "ES384", "ES512", "EdDSA"}
)


def validate_oidc_algorithms() -> tuple[str, ...]:
    """Ensure configured OIDC_ALLOWED_ALGORITHMS only permits asymmetric JWS algorithms."""
    algs = tuple(settings.oidc_algorithms)
    if not algs:
        raise ValueError("OIDC_ALLOWED_ALGORITHMS must not be empty")
    disallowed = [alg for alg in algs if alg not in ALLOWED_OIDC_ALGORITHMS]
    if disallowed:
        raise ValueError(
            f"Unsupported OIDC_ALLOWED_ALGORITHMS entry: {disallowed}; "
            f"allowed asymmetric algorithms are {sorted(ALLOWED_OIDC_ALGORITHMS)}"
        )
    return algs


_google_jwk_client: Optional[PyJWKClient] = None
_apple_jwk_client: Optional[PyJWKClient] = None


class MobileTokenVerificationError(ValueError):
    """Raised when a native Google or Apple ID token fails cryptographic validation."""


@dataclass(frozen=True)
class VerifiedMobileIdentity:
    provider: str
    provider_id: str
    email: str
    email_verified: bool
    name: str
    picture: Optional[str] = None


def _get_google_jwk_client() -> PyJWKClient:
    global _google_jwk_client
    if _google_jwk_client is None:
        _google_jwk_client = PyJWKClient(
            GOOGLE_JWKS_URL, cache_keys=True, lifespan=3600
        )
    return _google_jwk_client


def _get_apple_jwk_client() -> PyJWKClient:
    global _apple_jwk_client
    if _apple_jwk_client is None:
        _apple_jwk_client = PyJWKClient(APPLE_JWKS_URL, cache_keys=True, lifespan=3600)
    return _apple_jwk_client


def _verify_google_sync(id_token: str, allowed_audiences: list[str]) -> dict:
    allowed_algs = list(validate_oidc_algorithms())
    signing_key = _get_google_jwk_client().get_signing_key_from_jwt(id_token)
    return jwt.decode(
        id_token,
        signing_key.key,
        algorithms=allowed_algs,
        audience=allowed_audiences,
        issuer=["https://accounts.google.com", "accounts.google.com"],
    )


def _verify_apple_sync(identity_token: str, bundle_id: str) -> dict:
    allowed_algs = list(validate_oidc_algorithms())
    signing_key = _get_apple_jwk_client().get_signing_key_from_jwt(identity_token)
    return jwt.decode(
        identity_token,
        signing_key.key,
        algorithms=allowed_algs,
        audience=bundle_id,
        issuer="https://appleid.apple.com",
    )


async def verify_google_id_token(id_token: str) -> VerifiedMobileIdentity:
    """Verify a Google native iOS SDK id_token against Google's JWKS."""
    allowed_audiences = [
        cid.strip()
        for cid in (settings.ios_google_client_id, settings.google_client_id)
        if cid and cid.strip()
    ]
    if not allowed_audiences:
        raise RuntimeError("Google OAuth client ID is not configured")

    try:
        claims = await asyncio.to_thread(
            _verify_google_sync, id_token.strip(), allowed_audiences
        )
    except (PyJWTError, Exception) as exc:
        raise MobileTokenVerificationError(f"Invalid Google ID token: {exc}") from exc

    sub = str(claims.get("sub") or "").strip()
    email = str(claims.get("email") or "").strip().lower()
    if not sub or not email:
        raise MobileTokenVerificationError("Google ID token missing sub or email")

    raw_verified = claims.get("email_verified", False)
    email_verified = raw_verified is True or str(raw_verified).lower() == "true"
    display_name = str(claims.get("name") or email.split("@")[0]).strip()
    picture = claims.get("picture")
    return VerifiedMobileIdentity(
        provider="google",
        provider_id=sub,
        email=email,
        email_verified=email_verified,
        name=display_name,
        picture=str(picture) if picture else None,
    )


async def verify_apple_identity_token(
    identity_token: str,
    *,
    display_name_hint: Optional[str] = None,
) -> VerifiedMobileIdentity:
    """Verify an Apple Sign-In identityToken against Apple's JWKS."""
    bundle_id = (settings.ios_bundle_id or "").strip()
    if not bundle_id:
        raise RuntimeError("IOS_BUNDLE_ID is not configured")

    try:
        claims = await asyncio.to_thread(
            _verify_apple_sync, identity_token.strip(), bundle_id
        )
    except (PyJWTError, Exception) as exc:
        raise MobileTokenVerificationError(
            f"Invalid Apple identity token: {exc}"
        ) from exc

    sub = str(claims.get("sub") or "").strip()
    if not sub:
        raise MobileTokenVerificationError("Apple identity token missing sub")

    raw_email = str(claims.get("email") or "").strip().lower()
    if raw_email:
        email = raw_email
        raw_verified = claims.get("email_verified", True)
        email_verified = raw_verified is True or str(raw_verified).lower() == "true"
    else:
        email = f"{sub}@apple.placeholder"
        email_verified = False

    cleaned_hint = (display_name_hint or "").strip()
    fallback_name = raw_email.split("@")[0] if raw_email else "Kitabim Reader"
    return VerifiedMobileIdentity(
        provider="apple",
        provider_id=sub,
        email=email,
        email_verified=email_verified,
        name=(cleaned_hint or fallback_name)[:120],
        picture=None,
    )
