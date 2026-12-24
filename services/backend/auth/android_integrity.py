"""Verify Standard Play Integrity verdicts with Google using server credentials."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import logging
import re
import threading
import time
from typing import Any

import httpx

from app.utils.observability import log_json

logger = logging.getLogger("app.security.android_integrity")

PLAY_INTEGRITY_SCOPE = "https://www.googleapis.com/auth/playintegrity"
ANDROID_PACKAGE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(?:[.][A-Za-z][A-Za-z0-9_]*)+$")
MAX_TOKEN_AGE_MS = 120_000
MAX_CLOCK_SKEW_MS = 5_000
AUTH_REFRESH_TIMEOUT_SECONDS = 5.0
HTTP_TIMEOUT_SECONDS = 10.0

_credentials_lock = threading.Lock()
_cached_credentials: Any = None


def is_valid_package_name(package: str) -> bool:
    """Return True if package matches Android applicationId syntax."""
    return bool(package) and ANDROID_PACKAGE_RE.fullmatch(package) is not None


def _reset_credentials_cache() -> None:
    """Clear cached ADC credentials (used on 401 and in tests)."""
    global _cached_credentials
    with _credentials_lock:
        _cached_credentials = None


def _get_access_token() -> str:
    """Return a valid Play Integrity OAuth access token using cached ADC credentials."""
    import google.auth
    from google.auth.transport.requests import Request as GoogleAuthRequest

    class _BoundedAuthRequest(GoogleAuthRequest):
        def __call__(
            self, url, method="GET", body=None, headers=None, timeout=None, **kwargs
        ):
            effective_timeout = (
                AUTH_REFRESH_TIMEOUT_SECONDS
                if timeout is None
                else min(float(timeout), AUTH_REFRESH_TIMEOUT_SECONDS)
            )
            return super().__call__(
                url,
                method=method,
                body=body,
                headers=headers,
                timeout=effective_timeout,
                **kwargs,
            )

    global _cached_credentials
    with _credentials_lock:
        if _cached_credentials is None:
            _cached_credentials, _ = google.auth.default(scopes=[PLAY_INTEGRITY_SCOPE])
        if not _cached_credentials.valid or not _cached_credentials.token:
            _cached_credentials.refresh(_BoundedAuthRequest())
        return str(_cached_credentials.token)


def valid_verdict(payload: dict, package: str, challenge: str, now_ms: int) -> bool:
    """Validate a decoded Play Integrity tokenPayloadExternal dict."""
    if not isinstance(payload, dict) or not package or not challenge:
        return False
    try:
        request = payload["requestDetails"]
        app = payload["appIntegrity"]
        devices = payload["deviceIntegrity"]["deviceRecognitionVerdict"]
        request_hash = request["requestHash"]
        raw_ts = request["timestampMillis"]
        if (
            not isinstance(request_hash, str)
            or isinstance(raw_ts, bool)
            or not isinstance(raw_ts, (str, int))
        ):
            return False
        expected = (
            base64.urlsafe_b64encode(hashlib.sha256(challenge.encode("utf-8")).digest())
            .decode("ascii")
            .rstrip("=")
        )
        age = now_ms - int(raw_ts)
        return (
            request["requestPackageName"] == package
            and hmac.compare_digest(request_hash, expected)
            and -MAX_CLOCK_SKEW_MS <= age <= MAX_TOKEN_AGE_MS
            and app["appRecognitionVerdict"] == "PLAY_RECOGNIZED"
            and app["packageName"] == package
            and isinstance(devices, list)
            and "MEETS_DEVICE_INTEGRITY" in devices
            and payload["accountDetails"]["appLicensingVerdict"] == "LICENSED"
        )
    except (KeyError, TypeError, ValueError, OverflowError):
        return False


def _extract_google_error_summary(
    response: httpx.Response,
) -> tuple[str | None, str | None]:
    """Extract safe error.status and error.message fields from a Google API error body."""
    try:
        body = response.json()
    except ValueError:
        return None, None
    err = body.get("error") if isinstance(body, dict) else None
    if not isinstance(err, dict):
        return None, None
    status = str(err.get("status")) if err.get("status") else None
    message = str(err.get("message"))[:200] if err.get("message") else None
    return status, message


async def verify_integrity(package: str, challenge: str, token: str) -> bool:
    """Decode and validate a Standard Play Integrity token with Google."""
    if not is_valid_package_name(package):
        raise ValueError("Invalid Android package configuration")

    access_token = await asyncio.to_thread(_get_access_token)
    url = f"https://playintegrity.googleapis.com/v1/{package}:decodeIntegrityToken"
    async with httpx.AsyncClient(
        timeout=HTTP_TIMEOUT_SECONDS, follow_redirects=False
    ) as client:
        response = await client.post(
            url,
            headers={"Authorization": f"Bearer {access_token}"},
            json={"integrity_token": token},
        )

    if response.status_code == 400:
        err_status, err_message = _extract_google_error_summary(response)
        log_json(
            logger,
            logging.WARNING,
            "Play Integrity decode rejected request (HTTP 400)",
            package=package,
            google_status=err_status,
            google_message=err_message,
        )
        return False

    if response.status_code == 401:
        _reset_credentials_cache()

    response.raise_for_status()
    body = response.json()
    if not isinstance(body, dict):
        raise ValueError("Unexpected Play Integrity response format")
    payload = body.get("tokenPayloadExternal")
    return valid_verdict(payload, package, challenge, int(time.time() * 1000))
