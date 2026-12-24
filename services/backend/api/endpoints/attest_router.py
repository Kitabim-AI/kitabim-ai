"""Client attestation endpoints for iOS App Attest, Android Play Integrity, and Web Cloudflare Turnstile."""

from __future__ import annotations

import asyncio
import logging
from typing import Optional
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from slowapi import Limiter
from slowapi.util import get_remote_address
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.repositories.ios_app_attest_repository import IosAppAttestRepository
from app.db.session import get_session
from app.utils.observability import log_json
from auth.android_integrity import is_valid_package_name, verify_integrity
from auth.app_attest import (
    ATTEST_CHALLENGE_TTL_SECONDS,
    AttestationError,
    consume_attest_challenge,
    decode_b64_flexible,
    issue_attest_challenge,
    verify_apple_assertion,
    verify_apple_attestation,
    verify_turnstile_token,
)
from auth.jwt_handler import create_client_attest_token, create_web_clearance_token

router = APIRouter()
limiter = Limiter(key_func=get_remote_address)
logger = logging.getLogger("app.security.attest_router")

WEB_CLEARANCE_COOKIE = "kitabim_web_clearance"


class IosRegisterRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    key_id: str = Field(..., alias="keyId", min_length=1, max_length=256)
    challenge: str = Field(..., min_length=16, max_length=128)
    attestation_object: str = Field(..., alias="attestationObject", min_length=16)


class IosAssertRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    key_id: str = Field(..., alias="keyId", min_length=1, max_length=256)
    challenge: str = Field(..., min_length=16, max_length=128)
    assertion: str = Field(..., min_length=16)
    client_data: Optional[str] = Field(default=None, alias="clientData")


class TurnstileVerifyRequest(BaseModel):
    token: str = Field(..., min_length=1, max_length=4096)


@router.get("/challenge")
@limiter.limit("30/minute")
async def get_attest_challenge(request: Request):
    """Issue a single-use 2-minute challenge nonce for native client verification."""
    try:
        challenge = await issue_attest_challenge()
    except Exception as exc:
        log_json(
            logger,
            logging.ERROR,
            "Failed to issue attestation challenge",
            error=str(exc),
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Attestation challenge service unavailable",
        )
    return {"challenge": challenge, "expiresIn": ATTEST_CHALLENGE_TTL_SECONDS}


@router.post("/ios/register")
@limiter.limit("10/minute")
async def register_ios_app_attest(
    request: Request,
    payload: IosRegisterRequest,
    session: AsyncSession = Depends(get_session),
):
    """Verify an Apple DCAppAttestService attestationObject, store the device key, and mint a client JWT."""
    if not await consume_attest_challenge(payload.challenge):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired attestation challenge",
        )

    try:
        verified = verify_apple_attestation(
            key_id=payload.key_id,
            challenge=payload.challenge,
            attestation_b64=payload.attestation_object,
        )
    except AttestationError as exc:
        log_json(
            logger,
            logging.WARNING,
            "iOS App Attest registration rejected",
            ip=request.client.host if request.client else "unknown",
            reason=str(exc),
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"App attestation failed: {exc}",
        )

    repo = IosAppAttestRepository(session)
    await repo.register_key(
        key_id=verified.key_id,
        public_key_pem=verified.public_key_pem,
        environment=verified.environment,
        app_id=verified.app_id,
        sign_count=verified.sign_count,
    )
    await session.commit()

    client_token, expires_in = create_client_attest_token(verified.key_id, client="ios")
    return {"clientToken": client_token, "expiresIn": expires_in}


@router.post("/ios/assert")
@limiter.limit("30/minute")
async def assert_ios_app_attest(
    request: Request,
    payload: IosAssertRequest,
    session: AsyncSession = Depends(get_session),
):
    """Verify an Apple DCAppAttestService assertion against a registered key and mint a fresh client JWT."""
    if not await consume_attest_challenge(payload.challenge):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired attestation challenge",
        )

    repo = IosAppAttestRepository(session)
    record = await repo.get_active(payload.key_id.strip())
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Unknown or revoked App Attest key",
        )

    try:
        raw_client_data = (
            decode_b64_flexible(payload.client_data)
            if payload.client_data is not None
            else None
        )
        new_count = verify_apple_assertion(
            public_key_pem=record.public_key_pem,
            stored_sign_count=int(record.sign_count),
            challenge=payload.challenge,
            assertion_b64=payload.assertion,
            expected_app_id=record.app_id,
            client_data_bytes=raw_client_data,
        )
    except AttestationError as exc:
        log_json(
            logger,
            logging.WARNING,
            "iOS App Attest assertion rejected",
            key_id=record.key_id,
            ip=request.client.host if request.client else "unknown",
            reason=str(exc),
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"App assertion failed: {exc}",
        )

    advanced = await repo.advance_sign_count(
        record.key_id,
        previous_count=int(record.sign_count),
        new_count=new_count,
    )
    if not advanced:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="App assertion replay detected",
        )
    await session.commit()

    client_token, expires_in = create_client_attest_token(record.key_id, client="ios")
    return {"clientToken": client_token, "expiresIn": expires_in}


@router.post("/web/turnstile")
@limiter.limit("20/minute")
async def verify_web_turnstile(
    request: Request,
    response: Response,
    payload: TurnstileVerifyRequest,
):
    """Verify Cloudflare Turnstile token and issue a 24-hour HttpOnly web clearance cookie."""
    allowed_hosts = {
        h
        for origin in settings.cors_origins.split(",")
        if origin.strip()
        for h in [urlparse(origin.strip()).hostname]
        if h
    }
    client_ip = request.client.host if request.client else None

    try:
        hostname = await verify_turnstile_token(
            payload.token,
            remote_ip=client_ip,
            allowed_hostnames=allowed_hosts or None,
        )
    except AttestationError as exc:
        log_json(
            logger,
            logging.WARNING,
            "Web Turnstile verification failed",
            ip=client_ip or "unknown",
            reason=str(exc),
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Turnstile verification failed: {exc}",
        )

    clearance_token, expires_in = create_web_clearance_token(hostname, expire_hours=24)
    response.set_cookie(
        key=WEB_CLEARANCE_COOKIE,
        value=clearance_token,
        max_age=expires_in,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )
    return {"status": "ok", "expiresIn": expires_in}


class AndroidVerifyRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    challenge: str = Field(..., pattern=r"^[a-zA-Z0-9_-]{43}$")
    integrity_token: str = Field(
        ..., alias="integrityToken", min_length=16, max_length=32768
    )


@router.post("/android/verify")
@limiter.limit("10/minute")
async def verify_android(request: Request, payload: AndroidVerifyRequest):
    """Verify a Google Play Integrity token bound to a single-use challenge and mint a client JWT."""
    client_ip = request.client.host if request.client else "unknown"
    package = settings.android_package_name
    if not package:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Android verification is not configured",
        )
    if not is_valid_package_name(package):
        log_json(
            logger,
            logging.ERROR,
            "Android verification misconfigured: invalid ANDROID_PACKAGE_NAME",
            ip=client_ip,
            package=package,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Android verification is misconfigured",
        )

    try:
        fresh = await consume_attest_challenge(payload.challenge)
    except Exception as exc:
        log_json(
            logger,
            logging.WARNING,
            "Android challenge consumption unavailable",
            ip=client_ip,
            error_type=type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Verification unavailable",
        ) from None

    if not fresh:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired attestation challenge",
        )

    try:
        valid = await asyncio.wait_for(
            verify_integrity(
                package,
                payload.challenge,
                payload.integrity_token,
                allow_dev=settings.android_allow_dev_attest,
            ),
            timeout=18,
        )
    except ValueError as exc:
        log_json(
            logger,
            logging.ERROR,
            "Android verification error",
            ip=client_ip,
            package=package,
            error_type=type(exc).__name__,
            reason=str(exc),
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Verification unavailable",
        ) from None
    except Exception as exc:
        log_json(
            logger,
            logging.WARNING,
            "Android verification unavailable",
            ip=client_ip,
            package=package,
            error_type=type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Verification unavailable",
        ) from None

    if not valid:
        log_json(
            logger,
            logging.WARNING,
            "Android Play Integrity verification rejected",
            ip=client_ip,
            package=package,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Android verification failed",
        )

    token, ttl = create_client_attest_token(package, client="android")
    return {"clientToken": token, "expiresIn": ttl}
