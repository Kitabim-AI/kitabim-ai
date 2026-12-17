"""Comprehensive tests for multi-client API protection, Apple App Attest, native iOS sign-in, and Redis book leases."""

from __future__ import annotations

import base64
from dataclasses import replace as dc_replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
import struct
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
import pytest

BACKEND_DIR = str(Path(__file__).resolve().parents[1])
BACKEND_CORE_DIR = str(
    Path(__file__).resolve().parents[3] / "packages" / "backend-core"
)


def _setup_backend_paths() -> None:
    for m in list(sys.modules.keys()):
        if m == "api" or m.startswith("api.") or m == "main":
            del sys.modules[m]
    for p in [BACKEND_CORE_DIR, BACKEND_DIR]:
        if p in sys.path:
            sys.path.remove(p)
        sys.path.insert(0, p)


_setup_backend_paths()


# ── Minimal CBOR encoder for test vector construction ─────────────────────────


def _cbor_head(major: int, length: int) -> bytes:
    prefix = major << 5
    if length < 24:
        return bytes([prefix | length])
    if length < 256:
        return bytes([prefix | 24, length])
    if length < 65536:
        return bytes([prefix | 25]) + struct.pack(">H", length)
    return bytes([prefix | 26]) + struct.pack(">I", length)


def _cbor_encode(obj) -> bytes:
    if isinstance(obj, int):
        return _cbor_head(0, obj)
    if isinstance(obj, bytes):
        return _cbor_head(2, len(obj)) + obj
    if isinstance(obj, str):
        raw = obj.encode("utf-8")
        return _cbor_head(3, len(raw)) + raw
    if isinstance(obj, list):
        return _cbor_head(4, len(obj)) + b"".join(_cbor_encode(i) for i in obj)
    if isinstance(obj, dict):
        parts = []
        for k, v in obj.items():
            parts.append(_cbor_encode(k))
            parts.append(_cbor_encode(v))
        return _cbor_head(5, len(obj)) + b"".join(parts)
    raise TypeError(f"Unsupported type: {type(obj)}")


def _der_wrap(tag: int, body: bytes) -> bytes:
    if len(body) < 128:
        return bytes([tag, len(body)]) + body
    len_bytes = len(body).to_bytes((len(body).bit_length() + 7) // 8, "big")
    return bytes([tag, 0x80 | len(len_bytes)]) + len_bytes + body


def _build_apple_attest_fixture(
    *,
    team_id: str = "TEAM123456",
    bundle_id: str = "ai.kitabim.app",
    challenge: str = "challenge-nonce-1234567890",
    sandbox: bool = False,
):
    """Build a genuine cryptographic X.509 EC chain + CBOR Apple App Attest payload."""
    from auth.app_attest import (
        AAGUID_PRODUCTION,
        AAGUID_SANDBOX,
        APPLE_NONCE_EXTENSION_OID,
    )

    now = datetime.now(timezone.utc)
    root_key = ec.generate_private_key(ec.SECP384R1())
    inter_key = ec.generate_private_key(ec.SECP384R1())
    device_key = ec.generate_private_key(ec.SECP256R1())

    root_name = x509.Name(
        [x509.NameAttribute(NameOID.COMMON_NAME, "Test Apple App Attest Root CA")]
    )
    inter_name = x509.Name(
        [x509.NameAttribute(NameOID.COMMON_NAME, "Test Apple App Attest CA")]
    )
    leaf_name = x509.Name(
        [x509.NameAttribute(NameOID.COMMON_NAME, "Test Device Credential")]
    )

    root_cert = (
        x509.CertificateBuilder()
        .subject_name(root_name)
        .issuer_name(root_name)
        .public_key(root_key.public_key())
        .serial_number(1)
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=365))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(root_key, hashes.SHA384())
    )

    inter_cert = (
        x509.CertificateBuilder()
        .subject_name(inter_name)
        .issuer_name(root_name)
        .public_key(inter_key.public_key())
        .serial_number(2)
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=180))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .sign(root_key, hashes.SHA384())
    )

    uncompressed_pub = device_key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    key_id_bytes = hashlib.sha256(uncompressed_pub).digest()
    key_id_b64 = base64.b64encode(key_id_bytes).decode("ascii")

    app_id = f"{team_id}.{bundle_id}"
    rp_id_hash = hashlib.sha256(app_id.encode("utf-8")).digest()
    aaguid = AAGUID_SANDBOX if sandbox else AAGUID_PRODUCTION
    auth_data = (
        rp_id_hash
        + bytes([0x41])  # flags
        + struct.pack(">I", 0)  # signCount = 0
        + aaguid
        + struct.pack(">H", len(key_id_bytes))
        + key_id_bytes
    )

    client_data_hash = hashlib.sha256(challenge.encode("utf-8")).digest()
    nonce = hashlib.sha256(auth_data + client_data_hash).digest()
    # ASN.1: SEQUENCE { [1] { OCTET STRING (32-byte nonce) } }
    ext_der = _der_wrap(0x30, _der_wrap(0xA1, _der_wrap(0x04, nonce)))

    cred_cert = (
        x509.CertificateBuilder()
        .subject_name(leaf_name)
        .issuer_name(inter_name)
        .public_key(device_key.public_key())
        .serial_number(3)
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=30))
        .add_extension(
            x509.UnrecognizedExtension(APPLE_NONCE_EXTENSION_OID, ext_der),
            critical=False,
        )
        .sign(inter_key, hashes.SHA384())
    )

    cbor_bytes = _cbor_encode(
        {
            "fmt": "apple-appattest",
            "attStmt": {
                "x5c": [
                    cred_cert.public_bytes(serialization.Encoding.DER),
                    inter_cert.public_bytes(serialization.Encoding.DER),
                ],
                "receipt": b"receipt",
            },
            "authData": auth_data,
        }
    )
    root_pem = root_cert.public_bytes(serialization.Encoding.PEM)
    return {
        "key_id": key_id_b64,
        "attestation_b64": base64.b64encode(cbor_bytes).decode("ascii"),
        "root_pem": root_pem,
        "device_key": device_key,
        "rp_id_hash": rp_id_hash,
    }


# ── 1. Apple App Attest Cryptographic Unit Tests ──────────────────────────────


def test_apple_attestation_and_assertion_roundtrip():
    from auth.app_attest import (
        AttestationError,
        verify_apple_assertion,
        verify_apple_attestation,
    )

    challenge = "reg-challenge-abcdef1234567890"
    fx = _build_apple_attest_fixture(challenge=challenge)

    verified = verify_apple_attestation(
        key_id=fx["key_id"],
        challenge=challenge,
        attestation_b64=fx["attestation_b64"],
        team_id="TEAM123456",
        bundle_id="ai.kitabim.app",
        allow_sandbox=False,
        root_ca_pem=fx["root_pem"],
    )
    assert verified.key_id == fx["key_id"]
    assert verified.environment == "production"
    assert verified.app_id == "TEAM123456.ai.kitabim.app"

    # Build a valid assertion with sign_count = 1
    assert_challenge = "assert-challenge-9876543210abcdef"
    client_data = json.dumps(
        {"challenge": assert_challenge}, separators=(",", ":")
    ).encode("utf-8")
    assert_auth_data = fx["rp_id_hash"] + bytes([0x01]) + struct.pack(">I", 1)
    assert_nonce = hashlib.sha256(
        assert_auth_data + hashlib.sha256(client_data).digest()
    ).digest()
    sig = fx["device_key"].sign(assert_nonce, ec.ECDSA(hashes.SHA256()))
    assertion_b64 = base64.b64encode(
        _cbor_encode({"authenticatorData": assert_auth_data, "signature": sig})
    ).decode("ascii")

    new_count = verify_apple_assertion(
        public_key_pem=verified.public_key_pem,
        stored_sign_count=0,
        challenge=assert_challenge,
        assertion_b64=assertion_b64,
        expected_app_id="TEAM123456.ai.kitabim.app",
    )
    assert new_count == 1

    # Replay with same sign_count=1 must fail
    with pytest.raises(AttestationError, match="replay"):
        verify_apple_assertion(
            public_key_pem=verified.public_key_pem,
            stored_sign_count=1,
            challenge=assert_challenge,
            assertion_b64=assertion_b64,
            expected_app_id="TEAM123456.ai.kitabim.app",
        )


def test_apple_attestation_rejects_sandbox_when_disallowed_and_wrong_bundle():
    from auth.app_attest import AttestationError, verify_apple_attestation

    challenge = "sandbox-challenge-1234567890"
    fx = _build_apple_attest_fixture(challenge=challenge, sandbox=True)

    with pytest.raises(AttestationError, match="AAGUID"):
        verify_apple_attestation(
            key_id=fx["key_id"],
            challenge=challenge,
            attestation_b64=fx["attestation_b64"],
            team_id="TEAM123456",
            bundle_id="ai.kitabim.app",
            allow_sandbox=False,
            root_ca_pem=fx["root_pem"],
        )

    ok_sandbox = verify_apple_attestation(
        key_id=fx["key_id"],
        challenge=challenge,
        attestation_b64=fx["attestation_b64"],
        team_id="TEAM123456",
        bundle_id="ai.kitabim.app",
        allow_sandbox=True,
        root_ca_pem=fx["root_pem"],
    )
    assert ok_sandbox.environment == "sandbox"

    with pytest.raises(AttestationError, match="rpIdHash"):
        verify_apple_attestation(
            key_id=fx["key_id"],
            challenge=challenge,
            attestation_b64=fx["attestation_b64"],
            team_id="TEAM123456",
            bundle_id="com.evil.clone",
            allow_sandbox=True,
            root_ca_pem=fx["root_pem"],
        )


# ── 2. Unified verify_client Middleware & Named Multi-Worker CLI Keys ─────────


@pytest.mark.asyncio
async def test_named_cli_api_key_resolves_admin_worker_identity():
    from auth.dependencies import get_current_user_optional, match_cli_api_key
    from app.models.user import UserRole

    fake_pairs = (("mac-backfill", "sec-alpha-123"), ("mac-para-heal", "sec-beta-456"))
    with patch.object(
        type(__import__("app.core.config", fromlist=["settings"]).settings),
        "cli_api_key_pairs",
        new_callable=lambda: property(lambda self: fake_pairs),
    ):
        assert match_cli_api_key("sec-beta-456") == "mac-para-heal"
        assert match_cli_api_key("wrong-secret") is None

        user = await get_current_user_optional(
            credentials=None, db=AsyncMock(), x_cli_key="sec-beta-456"
        )
        assert user is not None
        assert user.id == "cli:mac-para-heal"
        assert user.email == "mac-para-heal@cli.kitabim.local"
        assert user.role == UserRole.ADMIN


def test_verify_client_middleware_enforces_all_three_channels():
    _setup_backend_paths()
    import main
    from auth import dependencies, jwt_handler
    from app.models.user import User, UserRole

    test_secret = "a" * 48
    now = datetime.now(timezone.utc)
    admin_user = User(
        id="u-admin",
        email="admin@kitabim.ai",
        display_name="Admin",
        role=UserRole.ADMIN,
        provider="google",
        provider_id="g1",
        created_at=now,
        updated_at=now,
        is_active=True,
    )

    mini = FastAPI()
    mini.middleware("http")(main.enforce_app_id)

    @mini.post("/api/books/test-write")
    async def _write_ep(request: Request):
        return {
            "ok": True,
            "cli_worker": getattr(request.state, "cli_worker_id", None),
        }

    @mini.get("/api/books/public-list")
    async def _read_ep():
        return {"ok": True}

    @mini.get("/api/covers/b1.jpg")
    async def _cover_ep():
        return {"cover": True}

    dev_settings = dc_replace(
        main.settings,
        jwt_secret_key=test_secret,
        jwt_active_kid="v1",
        jwt_rotation_secrets="",
        cli_api_keys="worker-1:cli-secret-99",
        security_app_id="",
        ios_attest_debug_token="sim-debug-xyz",
        environment="development",
    )
    prod_settings = dc_replace(dev_settings, environment="production")

    with (
        patch.object(main, "settings", dev_settings),
        patch.object(jwt_handler, "settings", dev_settings),
        patch.object(dependencies, "settings", dev_settings),
        patch.object(main, "_allowed_origins_set", frozenset({"https://kitabim.ai"})),
        patch.object(
            main, "_get_runtime_security_flags", AsyncMock(return_value=(False, True))
        ),
    ):
        ios_jwt, _ = jwt_handler.create_client_attest_token("ios-key-1", client="ios")
        admin_jwt = jwt_handler.create_access_token(admin_user)
        client = TestClient(mini)

        # 0. Raw curl POST & GET without proof -> 403 (since enforce_get=True)
        assert client.post("/api/books/test-write").status_code == 403
        assert client.get("/api/books/public-list").status_code == 403

        # Exempt browser asset GET (/api/covers/*) still works without headers
        assert client.get("/api/covers/b1.jpg").status_code == 200

        # 1a. iOS Channel: valid X-Kitabim-Client-Token passes both GET and POST
        assert (
            client.post(
                "/api/books/test-write",
                headers={"X-Kitabim-Client-Token": ios_jwt},
            ).status_code
            == 200
        )
        assert (
            client.get(
                "/api/books/public-list",
                headers={"X-Kitabim-Client-Token": ios_jwt},
            ).status_code
            == 200
        )

        # 1b. iOS Simulator debug token allowed in development, blocked in production
        assert (
            client.post(
                "/api/books/test-write",
                headers={"X-Kitabim-Debug-Token": "sim-debug-xyz"},
            ).status_code
            == 200
        )
        with patch.object(main, "settings", prod_settings):
            assert (
                client.post(
                    "/api/books/test-write",
                    headers={"X-Kitabim-Debug-Token": "sim-debug-xyz"},
                ).status_code
                == 403
            )

        # 2a. CLI / Staff Channel: Admin Bearer JWT passes
        assert (
            client.post(
                "/api/books/test-write",
                headers={"Authorization": f"Bearer {admin_jwt}"},
            ).status_code
            == 200
        )

        # 2b. CLI / Staff Channel: Named X-Kitabim-CLI-Key passes & stamps worker_id
        r_cli = client.post(
            "/api/books/test-write",
            headers={"X-Kitabim-CLI-Key": "cli-secret-99"},
        )
        assert r_cli.status_code == 200
        assert r_cli.json()["cli_worker"] == "worker-1"

        # 3. Web Channel: requires matching Origin (or Sec-Fetch-Site: same-origin)
        assert (
            client.post(
                "/api/books/test-write",
                headers={
                    "X-Kitabim-Client": "web",
                    "Origin": "https://evil.example.com",
                },
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/books/test-write",
                headers={
                    "X-Kitabim-Client": "web",
                    "Origin": "https://kitabim.ai",
                },
            ).status_code
            == 200
        )
        assert (
            client.get(
                "/api/books/public-list",
                headers={
                    "X-Kitabim-Client": "web",
                    "Sec-Fetch-Site": "same-origin",
                },
            ).status_code
            == 200
        )


# ── 3. Native iOS Sign-In (Apple Private Relay + Google) & JSON Logout ────────


@pytest.mark.asyncio
async def test_apple_mobile_token_exchange_allows_private_relay_and_returns_refresh_token():
    _setup_backend_paths()
    from api.endpoints import auth_router
    from auth import jwt_handler
    from auth.mobile_id_tokens import VerifiedMobileIdentity
    from app.models.user import User, UserRole

    test_secret = "b" * 48
    test_settings = dc_replace(
        auth_router.settings,
        jwt_secret_key=test_secret,
        jwt_active_kid="v1",
        jwt_rotation_secrets="",
    )
    now = datetime.now(timezone.utc)
    created_user = User(
        id="u-apple-1",
        email="abc123@privaterelay.appleid.com",
        display_name="Uyghur Reader",
        role=UserRole.READER,
        provider="apple",
        provider_id="apple-sub-001",
        created_at=now,
        updated_at=now,
        is_active=True,
    )

    mock_session = AsyncMock()
    mock_cfg_repo = AsyncMock()
    mock_cfg_repo.get_value = AsyncMock(side_effect=lambda k, d="": d)
    mock_req = MagicMock(spec=Request)
    mock_req.client = SimpleNamespace(host="198.51.100.10")
    mock_req.headers = {"User-Agent": "Kitabim-iOS/1.0"}

    with (
        patch.object(auth_router, "settings", test_settings),
        patch.object(jwt_handler, "settings", test_settings),
        patch.object(
            auth_router,
            "verify_apple_identity_token",
            AsyncMock(
                return_value=VerifiedMobileIdentity(
                    provider="apple",
                    provider_id="apple-sub-001",
                    email="abc123@privaterelay.appleid.com",
                    email_verified=True,
                    name="Uyghur Reader",
                )
            ),
        ),
        patch.object(auth_router, "get_user_by_provider", AsyncMock(return_value=None)),
        patch.object(auth_router, "get_user_by_email", AsyncMock(return_value=None)),
        patch.object(
            auth_router, "SystemConfigsRepository", return_value=mock_cfg_repo
        ),
        patch.object(auth_router, "create_user", AsyncMock(return_value=created_user)),
        patch.object(auth_router, "store_refresh_token", AsyncMock()),
    ):
        res = await auth_router.exchange_apple_mobile_token(
            request=mock_req,
            payload=auth_router.AppleMobileTokenRequest(
                identityToken="eyJhbGciOiJSUzI1NiIsImtpZCI6IjEifQ.fake.sig",
                displayName="Uyghur Reader",
            ),
            session=mock_session,
        )

    assert res["token_type"] == "bearer"
    assert res["access_token"]
    assert res["refresh_token"]


# ── 4. Parallel CLI Redis Book Leases & Optimistic expectedOcrVersion Guard ───


@pytest.mark.asyncio
async def test_book_lease_and_expected_ocr_version_conflict():
    _setup_backend_paths()
    from api.endpoints import books_router
    from app.models.schemas import BookLeaseRequest
    from app.models.user import User, UserRole
    from fastapi import HTTPException

    now = datetime.now(timezone.utc)
    admin = User(
        id="cli:worker-a",
        email="worker-a@cli.kitabim.local",
        display_name="worker-a",
        role=UserRole.ADMIN,
        provider="cli",
        provider_id="worker-a",
        created_at=now,
        updated_at=now,
        is_active=True,
    )

    store: dict[str, str] = {}

    class FakeRedis:
        async def set(self, k, v, nx=False, xx=False, ex=None):
            if nx and k in store:
                return False
            if xx and k not in store:
                return False
            store[k] = v
            return True

        async def get(self, k):
            return store.get(k)

        async def mget(self, keys):
            return [store.get(k) for k in keys]

        async def delete(self, k):
            store.pop(k, None)
            return 1

    fake_redis = FakeRedis()
    fake_book_1 = SimpleNamespace(
        id="book-1",
        title="Kitab 1",
        author="Author",
        volume=None,
        total_pages=1,
        status="ready",
        ocr_version="surya-2.5-v2",
        upload_date=now,
    )
    fake_book_2 = SimpleNamespace(
        id="book-2",
        title="Kitab 2",
        author="Author",
        volume=None,
        total_pages=1,
        status="ready",
        ocr_version="surya-2.5-v2",
        upload_date=now,
    )

    mock_books_repo = AsyncMock()
    mock_books_repo.get = AsyncMock(return_value=fake_book_1)
    mock_books_repo.count_pending_index_books = AsyncMock(return_value=0)
    mock_books_repo.list_backfill_candidates = AsyncMock(
        return_value=[fake_book_1, fake_book_2]
    )
    mock_cfg_repo = AsyncMock()
    mock_cfg_repo.get_value = AsyncMock(return_value="false")

    with (
        patch("app.utils.circuit_breaker.get_redis", return_value=fake_redis),
        patch.object(books_router, "BooksRepository", return_value=mock_books_repo),
        patch.object(
            books_router, "SystemConfigsRepository", return_value=mock_cfg_repo
        ),
    ):
        # Worker A acquires lease on book-1
        r1 = await books_router.acquire_book_ocr_lease(
            "book-1",
            BookLeaseRequest(worker_id="worker-a", purpose="heal"),
            current_user=admin,
            session=AsyncMock(),
        )
        assert r1.status == "leased"

        # Worker A renews its own lease -> succeeds
        r1_renew = await books_router.acquire_book_ocr_lease(
            "book-1",
            BookLeaseRequest(worker_id="worker-a", purpose="heal"),
            current_user=admin,
            session=AsyncMock(),
        )
        assert r1_renew.worker_id == "worker-a"

        # Worker B attempts to lease book-1 -> 409 Conflict
        with pytest.raises(HTTPException) as exc_info:
            await books_router.acquire_book_ocr_lease(
                "book-1",
                BookLeaseRequest(worker_id="worker-b", purpose="para-heal"),
                current_user=admin,
                session=AsyncMock(),
            )
        assert exc_info.value.status_code == 409

        # backfill-candidates filters out leased book-1, returning only book-2
        cands = await books_router.get_backfill_candidates(
            ocr_version="surya-2.5-v2+putuk-2.1",
            limit=100,
            current_user=admin,
            session=AsyncMock(),
        )
        assert [c.id for c in cands.candidates] == ["book-2"]

        # replace-ocr with stale expectedOcrVersion -> 409 Conflict
        stale_payload = json.dumps(
            {
                "ocrVersion": "surya-2.5-v2+putuk-2.2",
                "expectedOcrVersion": "surya-2.5-v2+putuk-2.1",
                "workerId": "worker-a",
                "pages": [{"pageNumber": 1, "text": "hello", "skipped": False}],
            }
        ).encode("utf-8")
        mock_req = MagicMock(spec=Request)
        mock_req.headers = {}
        mock_req.body = AsyncMock(return_value=stale_payload)

        with pytest.raises(HTTPException) as ver_exc:
            await books_router.replace_book_ocr(
                "book-1",
                request=mock_req,
                current_user=admin,
                session=AsyncMock(),
            )
        assert ver_exc.value.status_code == 409
        assert "OCR version conflict" in str(ver_exc.value.detail)
