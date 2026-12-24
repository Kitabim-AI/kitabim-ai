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


def check_verdict(
    payload: dict,
    package: str,
    challenge: str,
    now_ms: int,
    *,
    allow_dev: bool = False,
) -> tuple[bool, str | None, dict[str, Any]]:
    """Validate a decoded Play Integrity payload and return (ok, reason, safe_details).

    When allow_dev=True, still strictly enforces package name, challenge hash binding,
    and timestamp freshness, while relaxing appRecognitionVerdict, deviceRecognitionVerdict,
    and appLicensingVerdict for emulator/debug APK development testing.
    """
    if not isinstance(payload, dict) or not package or not challenge:
        return False, "invalid_payload_or_input", {}

    request = payload.get("requestDetails")
    if not isinstance(request, dict):
        return False, "missing_verdict_field", {"missing": "requestDetails"}

    try:
        request_hash = request["requestHash"]
        raw_ts = request["timestampMillis"]
        request_pkg = request["requestPackageName"]
    except KeyError as exc:
        return False, "missing_verdict_field", {"missing": str(exc)[:64]}

    if (
        not isinstance(request_hash, str)
        or isinstance(raw_ts, bool)
        or not isinstance(raw_ts, (str, int))
    ):
        return False, "invalid_request_detail_types", {}

    if request_pkg != package:
        return (
            False,
            "request_package_mismatch",
            {"request_package": str(request_pkg)[:128]},
        )

    expected = (
        base64.urlsafe_b64encode(hashlib.sha256(challenge.encode("utf-8")).digest())
        .decode("ascii")
        .rstrip("=")
    )
    if not hmac.compare_digest(request_hash, expected):
        return False, "request_hash_mismatch", {}

    try:
        age = now_ms - int(raw_ts)
    except (TypeError, ValueError, OverflowError):
        return False, "invalid_timestamp", {}

    if not (-MAX_CLOCK_SKEW_MS <= age <= MAX_TOKEN_AGE_MS):
        return False, "timestamp_out_of_window", {"age_ms": age}

    app = payload.get("appIntegrity")
    device_obj = payload.get("deviceIntegrity")
    account = payload.get("accountDetails")

    app_verdict = app.get("appRecognitionVerdict") if isinstance(app, dict) else None
    app_pkg = app.get("packageName") if isinstance(app, dict) else None
    devices = (
        device_obj.get("deviceRecognitionVerdict")
        if isinstance(device_obj, dict)
        else None
    )
    licensing_verdict = (
        account.get("appLicensingVerdict") if isinstance(account, dict) else None
    )

    if app_pkg is not None and app_pkg != package:
        return False, "app_package_mismatch", {"app_package": str(app_pkg)[:128]}

    if allow_dev:
        strict_ok = (
            app_verdict == "PLAY_RECOGNIZED"
            and app_pkg == package
            and isinstance(devices, list)
            and "MEETS_DEVICE_INTEGRITY" in devices
            and licensing_verdict == "LICENSED"
        )
        if strict_ok:
            return True, None, {}
        safe_devices = (
            [str(d)[:64] for d in devices[:5]]
            if isinstance(devices, list)
            else ([] if devices is None else type(devices).__name__)
        )
        return (
            True,
            "dev_mode_bypass",
            {
                "app_verdict": str(app_verdict)[:64]
                if app_verdict is not None
                else None,
                "device_verdicts": safe_devices,
                "licensing_verdict": (
                    str(licensing_verdict)[:64]
                    if licensing_verdict is not None
                    else None
                ),
            },
        )

    if not isinstance(app, dict):
        return False, "missing_verdict_field", {"missing": "appIntegrity"}
    if app_verdict is None:
        return False, "missing_verdict_field", {"missing": "appRecognitionVerdict"}
    if app_verdict != "PLAY_RECOGNIZED":
        return (
            False,
            "app_recognition_rejected",
            {"app_verdict": str(app_verdict)[:64]},
        )
    if app_pkg is None:
        return False, "missing_verdict_field", {"missing": "packageName"}

    if not isinstance(device_obj, dict):
        return False, "missing_verdict_field", {"missing": "deviceIntegrity"}
    if devices is None:
        return False, "missing_verdict_field", {"missing": "deviceRecognitionVerdict"}
    if not isinstance(devices, list) or "MEETS_DEVICE_INTEGRITY" not in devices:
        safe_devices = (
            [str(d)[:64] for d in devices[:5]]
            if isinstance(devices, list)
            else type(devices).__name__
        )
        return (
            False,
            "device_integrity_rejected",
            {"device_verdicts": safe_devices},
        )

    if not isinstance(account, dict):
        return False, "missing_verdict_field", {"missing": "accountDetails"}
    if licensing_verdict is None:
        return False, "missing_verdict_field", {"missing": "appLicensingVerdict"}
    if licensing_verdict != "LICENSED":
        return (
            False,
            "licensing_rejected",
            {"licensing_verdict": str(licensing_verdict)[:64]},
        )

    return True, None, {}


def valid_verdict(
    payload: dict,
    package: str,
    challenge: str,
    now_ms: int,
    *,
    allow_dev: bool = False,
) -> bool:
    """Validate a decoded Play Integrity tokenPayloadExternal dict."""
    ok, _, _ = check_verdict(payload, package, challenge, now_ms, allow_dev=allow_dev)
    return ok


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


async def verify_integrity(
    package: str, challenge: str, token: str, *, allow_dev: bool = False
) -> bool:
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
    ok, reason, details = check_verdict(
        payload, package, challenge, int(time.time() * 1000), allow_dev=allow_dev
    )
    if not ok:
        log_json(
            logger,
            logging.WARNING,
            "Play Integrity verdict check failed",
            package=package,
            reason=reason,
            **details,
        )
    elif reason == "dev_mode_bypass":
        log_json(
            logger,
            logging.WARNING,
            "Play Integrity accepted under dev mode",
            package=package,
            **details,
        )
    return ok
