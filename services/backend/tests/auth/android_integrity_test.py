"""Tests for Google Play Integrity verification, endpoint, and middleware enforcement."""

from __future__ import annotations

import asyncio
from dataclasses import replace as dc_replace
import time
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest

from auth import android_integrity, jwt_handler

PACKAGE = "com.example.reader"
CHALLENGE = "a" * 43
CHALLENGE_HASH = "ZtNPunH49FD35FWYhT5Tv8I7vRKQJ8uxMaL0_9eHjNA"
INTEGRITY_TOKEN = "eyJhbGciOiJBMjU2S1ciLCJlbmMiOiJBMjU2R0NNIn0.fake"


def _make_verdict(
    *,
    package: str = PACKAGE,
    request_hash: object = CHALLENGE_HASH,
    timestamp_ms: object = 1_000_000,
    app_verdict: str = "PLAY_RECOGNIZED",
    app_package: str = PACKAGE,
    device_verdicts: object = None,
    licensing_verdict: str = "LICENSED",
) -> dict:
    return {
        "requestDetails": {
            "requestPackageName": package,
            "timestampMillis": timestamp_ms,
            "requestHash": request_hash,
        },
        "appIntegrity": {
            "appRecognitionVerdict": app_verdict,
            "packageName": app_package,
        },
        "deviceIntegrity": {
            "deviceRecognitionVerdict": (
                ["MEETS_DEVICE_INTEGRITY"]
                if device_verdicts is None
                else device_verdicts
            )
        },
        "accountDetails": {"appLicensingVerdict": licensing_verdict},
    }


def _mock_async_client(response: httpx.Response) -> MagicMock:
    mock_client = AsyncMock()
    mock_client.post.return_value = response
    mock_cm = MagicMock()
    mock_cm.__aenter__ = AsyncMock(return_value=mock_client)
    mock_cm.__aexit__ = AsyncMock(return_value=False)
    return mock_cm


# ── Verdict & package validation tests ────────────────────────────────────────


def test_valid_verdict_accepts_valid_payload():
    assert android_integrity.valid_verdict(
        _make_verdict(), PACKAGE, CHALLENGE, 1_000_000
    )


def test_valid_verdict_rejects_wrong_package():
    assert not android_integrity.valid_verdict(
        _make_verdict(), "com.other.app", CHALLENGE, 1_000_000
    )


def test_valid_verdict_rejects_changed_challenge():
    assert not android_integrity.valid_verdict(
        _make_verdict(), PACKAGE, "b" * 43, 1_000_000
    )


@pytest.mark.parametrize("ts", ["879999", "1006000", "", True, False, 1000000.5, None])
def test_valid_verdict_rejects_invalid_timestamps(ts):
    assert not android_integrity.valid_verdict(
        _make_verdict(timestamp_ms=ts), PACKAGE, CHALLENGE, 1_000_000
    )


@pytest.mark.parametrize(
    "kwargs",
    [
        {"app_verdict": "UNRECOGNIZED_VERSION"},
        {"app_package": "com.example.other"},
        {"device_verdicts": ["MEETS_BASIC_INTEGRITY"]},
        {"device_verdicts": "MEETS_DEVICE_INTEGRITY"},
        {"licensing_verdict": "UNLICENSED"},
        {"request_hash": None},
        {"request_hash": 12345},
    ],
)
def test_valid_verdict_rejects_bad_verdicts(kwargs):
    assert not android_integrity.valid_verdict(
        _make_verdict(**kwargs), PACKAGE, CHALLENGE, 1_000_000
    )


def test_valid_verdict_rejects_missing_fields():
    assert not android_integrity.valid_verdict({}, PACKAGE, CHALLENGE, 1_000_000)


@pytest.mark.parametrize(
    "pkg,expected",
    [
        ("com.example.reader", True),
        ("ai.kitabim.app_1", True),
        ("single", False),
        ("", False),
        ("com.example/evil", False),
        ("com.1bad.app", False),
    ],
)
def test_is_valid_package_name(pkg, expected):
    assert android_integrity.is_valid_package_name(pkg) is expected


# ── verify_integrity() HTTP & credential caching tests ────────────────────────


@pytest.mark.asyncio
async def test_verify_integrity_rejects_invalid_package():
    with pytest.raises(ValueError, match="Invalid Android package"):
        await android_integrity.verify_integrity(
            "invalid/pkg", CHALLENGE, INTEGRITY_TOKEN
        )


@pytest.mark.asyncio
async def test_verify_integrity_calls_google_and_accepts_valid_verdict():
    now_ms = int(time.time() * 1000)
    resp = httpx.Response(
        200,
        json={"tokenPayloadExternal": _make_verdict(timestamp_ms=str(now_ms))},
        request=httpx.Request(
            "POST",
            f"https://playintegrity.googleapis.com/v1/{PACKAGE}:decodeIntegrityToken",
        ),
    )
    mock_cm = _mock_async_client(resp)

    with (
        patch.object(android_integrity, "_get_access_token", return_value="tok-123"),
        patch.object(android_integrity.httpx, "AsyncClient", return_value=mock_cm),
    ):
        assert await android_integrity.verify_integrity(
            PACKAGE, CHALLENGE, INTEGRITY_TOKEN
        )

    mock_client = mock_cm.__aenter__.return_value
    mock_client.post.assert_awaited_once_with(
        f"https://playintegrity.googleapis.com/v1/{PACKAGE}:decodeIntegrityToken",
        headers={"Authorization": "Bearer tok-123"},
        json={"integrity_token": INTEGRITY_TOKEN},
    )


@pytest.mark.asyncio
async def test_verify_integrity_http_400_returns_false_and_logs_without_token(caplog):
    resp = httpx.Response(
        400,
        json={
            "error": {
                "status": "INVALID_ARGUMENT",
                "message": "Invalid integrity token",
            }
        },
        request=httpx.Request("POST", "https://playintegrity.googleapis.com/v1/test"),
    )
    mock_cm = _mock_async_client(resp)

    with (
        patch.object(android_integrity, "_get_access_token", return_value="tok-123"),
        patch.object(android_integrity.httpx, "AsyncClient", return_value=mock_cm),
        caplog.at_level("WARNING", logger="app.security.android_integrity"),
    ):
        assert not await android_integrity.verify_integrity(
            PACKAGE, CHALLENGE, INTEGRITY_TOKEN
        )

    assert len(caplog.records) == 1
    fields = getattr(caplog.records[0], "fields", {})
    assert fields.get("google_status") == "INVALID_ARGUMENT"
    assert INTEGRITY_TOKEN not in caplog.text
    assert INTEGRITY_TOKEN not in str(fields)


@pytest.mark.asyncio
async def test_verify_integrity_http_401_resets_cache_and_raises():
    resp = httpx.Response(
        401,
        json={"error": {"status": "UNAUTHENTICATED", "message": "Invalid token"}},
        request=httpx.Request("POST", "https://playintegrity.googleapis.com/v1/test"),
    )
    mock_cm = _mock_async_client(resp)

    with (
        patch.object(android_integrity, "_get_access_token", return_value="tok-old"),
        patch.object(android_integrity.httpx, "AsyncClient", return_value=mock_cm),
        patch.object(android_integrity, "_reset_credentials_cache") as mock_reset,
    ):
        with pytest.raises(httpx.HTTPStatusError):
            await android_integrity.verify_integrity(
                PACKAGE, CHALLENGE, INTEGRITY_TOKEN
            )

    mock_reset.assert_called_once()


@pytest.mark.asyncio
async def test_verify_integrity_http_500_raises():
    resp = httpx.Response(
        500,
        json={"error": {"status": "INTERNAL"}},
        request=httpx.Request("POST", "https://playintegrity.googleapis.com/v1/test"),
    )
    mock_cm = _mock_async_client(resp)

    with (
        patch.object(android_integrity, "_get_access_token", return_value="tok-123"),
        patch.object(android_integrity.httpx, "AsyncClient", return_value=mock_cm),
    ):
        with pytest.raises(httpx.HTTPStatusError):
            await android_integrity.verify_integrity(
                PACKAGE, CHALLENGE, INTEGRITY_TOKEN
            )


@pytest.mark.asyncio
async def test_verify_integrity_handles_non_dict_and_missing_payload():
    list_resp = httpx.Response(
        200,
        json=[],
        request=httpx.Request("POST", "https://playintegrity.googleapis.com/v1/test"),
    )
    with (
        patch.object(android_integrity, "_get_access_token", return_value="tok-123"),
        patch.object(
            android_integrity.httpx,
            "AsyncClient",
            return_value=_mock_async_client(list_resp),
        ),
    ):
        with pytest.raises(ValueError, match="Unexpected Play Integrity response"):
            await android_integrity.verify_integrity(
                PACKAGE, CHALLENGE, INTEGRITY_TOKEN
            )

    empty_resp = httpx.Response(
        200,
        json={},
        request=httpx.Request("POST", "https://playintegrity.googleapis.com/v1/test"),
    )
    with (
        patch.object(android_integrity, "_get_access_token", return_value="tok-123"),
        patch.object(
            android_integrity.httpx,
            "AsyncClient",
            return_value=_mock_async_client(empty_resp),
        ),
    ):
        assert not await android_integrity.verify_integrity(
            PACKAGE, CHALLENGE, INTEGRITY_TOKEN
        )


def test_get_access_token_caches_credentials_and_refreshes_when_invalid():
    android_integrity._reset_credentials_cache()
    fake_creds = MagicMock()
    fake_creds.valid = False
    fake_creds.token = None

    def _refresh(_req):
        fake_creds.valid = True
        fake_creds.token = "cached-tok-1"

    fake_creds.refresh.side_effect = _refresh

    try:
        with patch(
            "google.auth.default", return_value=(fake_creds, "proj-1")
        ) as mock_default:
            assert android_integrity._get_access_token() == "cached-tok-1"
            assert android_integrity._get_access_token() == "cached-tok-1"
            assert mock_default.call_count == 1
            assert fake_creds.refresh.call_count == 1

            fake_creds.valid = False
            assert android_integrity._get_access_token() == "cached-tok-1"
            assert mock_default.call_count == 1
            assert fake_creds.refresh.call_count == 2
    finally:
        android_integrity._reset_credentials_cache()


# ── POST /api/attest/android/verify endpoint tests ────────────────────────────


def _build_attest_client() -> tuple[TestClient, object]:
    from api.endpoints import attest_router

    mini = FastAPI()
    mini.include_router(attest_router.router, prefix="/api/attest")
    return TestClient(mini), attest_router


def test_verify_android_endpoint_unconfigured_and_malformed_package():
    client, attest_router = _build_attest_client()
    mock_consume = AsyncMock(return_value=True)

    with (
        patch.object(
            attest_router,
            "settings",
            dc_replace(attest_router.settings, android_package_name=""),
        ),
        patch.object(attest_router, "consume_attest_challenge", mock_consume),
    ):
        resp = client.post(
            "/api/attest/android/verify",
            json={"challenge": CHALLENGE, "integrityToken": INTEGRITY_TOKEN},
        )
    assert resp.status_code == 503
    mock_consume.assert_not_awaited()

    with (
        patch.object(
            attest_router,
            "settings",
            dc_replace(attest_router.settings, android_package_name="bad/pkg"),
        ),
        patch.object(attest_router, "consume_attest_challenge", mock_consume),
    ):
        resp = client.post(
            "/api/attest/android/verify",
            json={"challenge": CHALLENGE, "integrityToken": INTEGRITY_TOKEN},
        )
    assert resp.status_code == 503
    assert resp.json()["detail"] == "Android verification is misconfigured"
    mock_consume.assert_not_awaited()


def test_verify_android_endpoint_challenge_errors_and_success():
    client, attest_router = _build_attest_client()
    test_settings = dc_replace(
        attest_router.settings,
        android_package_name=PACKAGE,
        jwt_secret_key="a" * 48,
        jwt_active_kid="v1",
        jwt_rotation_secrets="",
    )

    with (
        patch.object(attest_router, "settings", test_settings),
        patch.object(jwt_handler, "settings", test_settings),
    ):
        # snake_case accepted alongside camelCase via populate_by_name=True
        with (
            patch.object(
                attest_router, "consume_attest_challenge", AsyncMock(return_value=True)
            ),
            patch.object(
                attest_router, "verify_integrity", AsyncMock(return_value=True)
            ),
        ):
            r_snake = client.post(
                "/api/attest/android/verify",
                json={"challenge": CHALLENGE, "integrity_token": INTEGRITY_TOKEN},
            )
        assert r_snake.status_code == 200

        # Replayed / invalid challenge -> 400
        with patch.object(
            attest_router, "consume_attest_challenge", AsyncMock(return_value=False)
        ):
            r_stale = client.post(
                "/api/attest/android/verify",
                json={"challenge": CHALLENGE, "integrityToken": INTEGRITY_TOKEN},
            )
        assert r_stale.status_code == 400

        # Challenge store failure -> 503
        with patch.object(
            attest_router,
            "consume_attest_challenge",
            AsyncMock(side_effect=RuntimeError("redis down")),
        ):
            r_redis = client.post(
                "/api/attest/android/verify",
                json={"challenge": CHALLENGE, "integrityToken": INTEGRITY_TOKEN},
            )
        assert r_redis.status_code == 503

        # Integrity verdict rejected -> 403
        with (
            patch.object(
                attest_router, "consume_attest_challenge", AsyncMock(return_value=True)
            ),
            patch.object(
                attest_router, "verify_integrity", AsyncMock(return_value=False)
            ),
        ):
            r_bad = client.post(
                "/api/attest/android/verify",
                json={"challenge": CHALLENGE, "integrityToken": INTEGRITY_TOKEN},
            )
        assert r_bad.status_code == 403

        # Google timeout / outage -> 503
        with (
            patch.object(
                attest_router, "consume_attest_challenge", AsyncMock(return_value=True)
            ),
            patch.object(
                attest_router,
                "verify_integrity",
                AsyncMock(side_effect=asyncio.TimeoutError()),
            ),
        ):
            r_timeout = client.post(
                "/api/attest/android/verify",
                json={"challenge": CHALLENGE, "integrityToken": INTEGRITY_TOKEN},
            )
        assert r_timeout.status_code == 503

        # Valid verdict -> 200 with client="android" and sub=PACKAGE JWT
        with (
            patch.object(
                attest_router, "consume_attest_challenge", AsyncMock(return_value=True)
            ),
            patch.object(
                attest_router, "verify_integrity", AsyncMock(return_value=True)
            ),
        ):
            r_ok = client.post(
                "/api/attest/android/verify",
                json={"challenge": CHALLENGE, "integrityToken": INTEGRITY_TOKEN},
            )
        assert r_ok.status_code == 200
        body = r_ok.json()
        decoded = jwt_handler.decode_jwt(
            body["clientToken"], expected_type="client_attest"
        )
        assert decoded["client"] == "android"
        assert decoded["sub"] == PACKAGE
        assert body["expiresIn"] > 0


# ── Middleware tests for Android client_attest JWTs ───────────────────────────


def test_enforce_app_id_validates_android_token_subject_and_config():
    import main

    mini = FastAPI()
    mini.middleware("http")(main.enforce_app_id)

    @mini.post("/api/books/test-write")
    async def _write_ep():
        return {"ok": True}

    configured = dc_replace(
        main.settings,
        android_package_name=PACKAGE,
        jwt_secret_key="a" * 48,
        jwt_active_kid="v1",
        jwt_rotation_secrets="",
        security_app_id="",
        environment="production",
    )
    unconfigured = dc_replace(configured, android_package_name="")

    with (
        patch.object(main, "settings", configured),
        patch.object(jwt_handler, "settings", configured),
        patch.object(main, "_allowed_origins_set", frozenset()),
        patch.object(
            main, "_get_runtime_security_flags", AsyncMock(return_value=(False, True))
        ),
    ):
        good_tok, _ = jwt_handler.create_client_attest_token(PACKAGE, client="android")
        wrong_sub_tok, _ = jwt_handler.create_client_attest_token(
            "com.other.app", client="android"
        )
        client = TestClient(mini)

        assert (
            client.post(
                "/api/books/test-write",
                headers={"X-Kitabim-Client-Token": good_tok},
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/books/test-write",
                headers={"X-Kitabim-Client-Token": wrong_sub_tok},
            ).status_code
            == 403
        )

        with patch.object(main, "settings", unconfigured):
            assert (
                client.post(
                    "/api/books/test-write",
                    headers={"X-Kitabim-Client-Token": good_tok},
                ).status_code
                == 403
            )


# ── Verdict diagnostic logging tests ──────────────────────────────────────────


def test_check_verdict_returns_specific_non_sensitive_reasons():
    ok, reason, details = android_integrity.check_verdict(
        _make_verdict(app_verdict="UNRECOGNIZED_VERSION"), PACKAGE, CHALLENGE, 1_000_000
    )
    assert not ok
    assert reason == "app_recognition_rejected"
    assert details == {"app_verdict": "UNRECOGNIZED_VERSION"}

    ok, reason, details = android_integrity.check_verdict(
        _make_verdict(request_hash="wrong"), PACKAGE, CHALLENGE, 1_000_000
    )
    assert not ok
    assert reason == "request_hash_mismatch"
    assert details == {}

    ok, reason, details = android_integrity.check_verdict(
        _make_verdict(device_verdicts=["MEETS_BASIC_INTEGRITY"]),
        PACKAGE,
        CHALLENGE,
        1_000_000,
    )
    assert not ok
    assert reason == "device_integrity_rejected"
    assert details == {"device_verdicts": ["MEETS_BASIC_INTEGRITY"]}

    ok, reason, details = android_integrity.check_verdict(
        _make_verdict(licensing_verdict="UNLICENSED"), PACKAGE, CHALLENGE, 1_000_000
    )
    assert not ok
    assert reason == "licensing_rejected"
    assert details == {"licensing_verdict": "UNLICENSED"}


def test_verify_integrity_logs_reason_without_secrets(caplog):
    now_ms = int(time.time() * 1000)
    resp = httpx.Response(
        200,
        json={
            "tokenPayloadExternal": _make_verdict(
                timestamp_ms=now_ms,
                app_verdict="UNRECOGNIZED_VERSION",
            )
        },
        request=httpx.Request(
            "POST",
            f"https://playintegrity.googleapis.com/v1/{PACKAGE}:decodeIntegrityToken",
        ),
    )
    with (
        patch.object(android_integrity, "_get_access_token", return_value="tok"),
        patch.object(
            android_integrity.httpx,
            "AsyncClient",
            return_value=_mock_async_client(resp),
        ),
        caplog.at_level("WARNING", logger="app.security.android_integrity"),
    ):
        assert not asyncio.run(
            android_integrity.verify_integrity(PACKAGE, CHALLENGE, INTEGRITY_TOKEN)
        )

    assert len(caplog.records) == 1
    record = caplog.records[0]
    fields = record.fields
    assert record.getMessage() == "Play Integrity verdict check failed"
    assert fields["package"] == PACKAGE
    assert fields["reason"] == "app_recognition_rejected"
    assert fields["app_verdict"] == "UNRECOGNIZED_VERSION"
    serialized = f"{record.getMessage()} {fields}"
    assert INTEGRITY_TOKEN not in serialized
    assert CHALLENGE not in serialized
    assert CHALLENGE_HASH not in serialized


def test_check_verdict_dev_mode_relaxes_verdicts_only():
    emulator_payload = {
        "requestDetails": {
            "requestPackageName": PACKAGE,
            "timestampMillis": 1_000_000,
            "requestHash": CHALLENGE_HASH,
        },
        "appIntegrity": {
            "appRecognitionVerdict": "UNRECOGNIZED_VERSION",
            "packageName": PACKAGE,
        },
        "deviceIntegrity": {},
        "accountDetails": {"appLicensingVerdict": "UNEVALUATED"},
    }

    # Strict mode rejects and reports appRecognitionVerdict before missing deviceRecognitionVerdict
    ok, reason, details = android_integrity.check_verdict(
        emulator_payload, PACKAGE, CHALLENGE, 1_000_000, allow_dev=False
    )
    assert not ok
    assert reason == "app_recognition_rejected"
    assert details == {"app_verdict": "UNRECOGNIZED_VERSION"}

    # Dev mode accepts emulator/unrecognized/unlicensed with dev_mode_bypass marker
    ok, reason, details = android_integrity.check_verdict(
        emulator_payload, PACKAGE, CHALLENGE, 1_000_000, allow_dev=True
    )
    assert ok
    assert reason == "dev_mode_bypass"
    assert details["app_verdict"] == "UNRECOGNIZED_VERSION"
    assert details["device_verdicts"] == []
    assert details["licensing_verdict"] == "UNEVALUATED"

    # Dev mode still strictly rejects wrong package, wrong challenge hash, and stale timestamp
    bad_hash = {
        **emulator_payload,
        "requestDetails": {**emulator_payload["requestDetails"], "requestHash": "bad"},
    }
    assert not android_integrity.valid_verdict(
        bad_hash, PACKAGE, CHALLENGE, 1_000_000, allow_dev=True
    )
    bad_pkg = {
        **emulator_payload,
        "requestDetails": {
            **emulator_payload["requestDetails"],
            "requestPackageName": "com.other.app",
        },
    }
    assert not android_integrity.valid_verdict(
        bad_pkg, PACKAGE, CHALLENGE, 1_000_000, allow_dev=True
    )
    stale = {
        **emulator_payload,
        "requestDetails": {
            **emulator_payload["requestDetails"],
            "timestampMillis": 1_000_000 - 121_000,
        },
    }
    assert not android_integrity.valid_verdict(
        stale, PACKAGE, CHALLENGE, 1_000_000, allow_dev=True
    )
    wrong_app_pkg = {
        **emulator_payload,
        "appIntegrity": {
            **emulator_payload["appIntegrity"],
            "packageName": "com.other.app",
        },
    }
    assert not android_integrity.valid_verdict(
        wrong_app_pkg, PACKAGE, CHALLENGE, 1_000_000, allow_dev=True
    )
