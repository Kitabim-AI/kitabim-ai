"""Self-hosted Apple App Attest (DCAppAttestService) & Cloudflare Turnstile verification."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import logging
import secrets
import struct
from typing import Any, Optional

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
import httpx

from app.core.config import settings
from app.utils.circuit_breaker import get_redis

logger = logging.getLogger("app.security.attest")

# Official Apple App Attestation Root CA (SHA-256: 1C:B9:82:3B:A2:8B:A6:AD:2D:33:A0:06:94:1D:E2:AE:4F:51:3E:F1:D4:E8:31:B9:F7:E0:FA:7B:62:42:C9:32)
APPLE_APP_ATTEST_ROOT_CA_PEM = b"""-----BEGIN CERTIFICATE-----
MIICITCCAaegAwIBAgIQC/O+DvHN0uD7jG5yH2IXmDAKBggqhkjOPQQDAzBSMSYw
JAYDVQQDDB1BcHBsZSBBcHAgQXR0ZXN0YXRpb24gUm9vdCBDQTETMBEGA1UECgwK
QXBwbGUgSW5jLjETMBEGA1UECAwKQ2FsaWZvcm5pYTAeFw0yMDAzMTgxODMyNTNa
Fw00NTAzMTUwMDAwMDBaMFIxJjAkBgNVBAMMHUFwcGxlIEFwcCBBdHRlc3RhdGlv
biBSb290IENBMRMwEQYDVQQKDApBcHBsZSBJbmMuMRMwEQYDVQQIDApDYWxpZm9y
bmlhMHYwEAYHKoZIzj0CAQYFK4EEACIDYgAERTHhmLW07ATaFQIEVwTtT4dyctdh
NbJhFs/Ii2FdCgAHGbpphY3+d8qjuDngIN3WVhQUBHAoMeQ/cLiP1sOUtgjqK9au
Yen1mMEvRq9Sk3Jm5X8U62H+xTD3FE9TgS41o0IwQDAPBgNVHRMBAf8EBTADAQH/
MB0GA1UdDgQWBBSskRBTM72+aEH/pwyp5frq5eWKoTAOBgNVHQ8BAf8EBAMCAQYw
CgYIKoZIzj0EAwMDaAAwZQIwQgFGnByvsiVbpTKwSga0kP0e8EeDS4+sQmTvb7vn
53O5+FRXgeLhpJ06ysC5PrOyAjEAp5U4xDgEgllF7En3VcE3iexZZtKeYnpqtijV
oyFraWVIyd/dganmrduC1bmTBGwD
-----END CERTIFICATE-----
"""

APPLE_NONCE_EXTENSION_OID = x509.ObjectIdentifier("1.2.840.113635.100.8.2")
AAGUID_PRODUCTION = b"appattest\x00\x00\x00\x00\x00\x00\x00"
AAGUID_SANDBOX = b"appattestdevelop"

ATTEST_CHALLENGE_TTL_SECONDS = 120
TURNSTILE_VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"

_CONSUME_NONCE_LUA = """
local val = redis.call('GET', KEYS[1])
if val then
    redis.call('DEL', KEYS[1])
end
return val
"""


class AttestationError(ValueError):
    """Raised when Apple App Attest or Web Turnstile verification fails."""


@dataclass(frozen=True)
class VerifiedAttestation:
    key_id: str
    public_key_pem: str
    environment: str
    app_id: str
    sign_count: int


def decode_b64_flexible(value: str) -> bytes:
    """Decode standard or URL-safe base64 with optional padding."""
    cleaned = (value or "").strip()
    if not cleaned:
        raise AttestationError("Empty base64 value")
    padded = cleaned + "=" * (-len(cleaned) % 4)
    try:
        if "-" in padded or "_" in padded:
            return base64.urlsafe_b64decode(padded)
        return base64.b64decode(padded)
    except Exception as exc:
        raise AttestationError(f"Invalid base64 encoding: {exc}") from exc


def decode_cbor(data: bytes) -> Any:
    """Decode CBOR bytes using cbor2 when available, with an RFC 8949 fallback."""
    try:
        import cbor2  # type: ignore

        return cbor2.loads(data)
    except ImportError:
        val, idx = _decode_cbor_item(memoryview(data), 0)
        if idx != len(data):
            raise AttestationError("Trailing bytes after CBOR payload")
        return val
    except Exception as exc:
        raise AttestationError(f"Invalid CBOR payload: {exc}") from exc


def _read_cbor_length(buf: memoryview, pos: int, info: int) -> tuple[int, int]:
    if info < 24:
        return info, pos
    if info == 24:
        if pos + 1 > len(buf):
            raise AttestationError("Truncated CBOR uint8")
        return buf[pos], pos + 1
    if info == 25:
        if pos + 2 > len(buf):
            raise AttestationError("Truncated CBOR uint16")
        return struct.unpack(">H", buf[pos : pos + 2])[0], pos + 2
    if info == 26:
        if pos + 4 > len(buf):
            raise AttestationError("Truncated CBOR uint32")
        return struct.unpack(">I", buf[pos : pos + 4])[0], pos + 4
    if info == 27:
        if pos + 8 > len(buf):
            raise AttestationError("Truncated CBOR uint64")
        return struct.unpack(">Q", buf[pos : pos + 8])[0], pos + 8
    raise AttestationError(f"Unsupported CBOR additional info: {info}")


def _decode_cbor_item(buf: memoryview, pos: int, depth: int = 0) -> tuple[Any, int]:
    if depth > 16 or pos >= len(buf):
        raise AttestationError("Unexpected end or excessive nesting in CBOR")
    initial = buf[pos]
    pos += 1
    major = initial >> 5
    info = initial & 0x1F
    length, pos = _read_cbor_length(buf, pos, info)

    if major == 0:
        return length, pos
    if major == 1:
        return -1 - length, pos
    if major == 2:
        if pos + length > len(buf):
            raise AttestationError("Truncated CBOR byte string")
        return bytes(buf[pos : pos + length]), pos + length
    if major == 3:
        if pos + length > len(buf):
            raise AttestationError("Truncated CBOR text string")
        try:
            return bytes(buf[pos : pos + length]).decode("utf-8"), pos + length
        except UnicodeDecodeError as exc:
            raise AttestationError("Invalid UTF-8 in CBOR text string") from exc
    if major == 4:
        arr = []
        for _ in range(length):
            item, pos = _decode_cbor_item(buf, pos, depth + 1)
            arr.append(item)
        return arr, pos
    if major == 5:
        mapping: dict[Any, Any] = {}
        for _ in range(length):
            k, pos = _decode_cbor_item(buf, pos, depth + 1)
            v, pos = _decode_cbor_item(buf, pos, depth + 1)
            mapping[k] = v
        return mapping, pos
    if major == 7:
        if info == 20:
            return False, pos
        if info == 21:
            return True, pos
        if info == 22:
            return None, pos
    raise AttestationError(f"Unsupported CBOR major type: {major}")


def _read_der_tlv(data: bytes, offset: int = 0) -> tuple[int, bytes, int]:
    """Read one DER Tag-Length-Value tuple, returning (tag, value_bytes, next_offset)."""
    if offset + 2 > len(data):
        raise AttestationError("Truncated ASN.1 DER header")
    tag = data[offset]
    first_len = data[offset + 1]
    pos = offset + 2
    if first_len < 0x80:
        length = first_len
    else:
        num_bytes = first_len & 0x7F
        if num_bytes == 0 or num_bytes > 4 or pos + num_bytes > len(data):
            raise AttestationError("Invalid ASN.1 DER length")
        length = int.from_bytes(data[pos : pos + num_bytes], "big")
        pos += num_bytes
    if pos + length > len(data):
        raise AttestationError("Truncated ASN.1 DER value")
    return tag, data[pos : pos + length], pos + length


def extract_apple_cert_nonce(cert: x509.Certificate) -> bytes:
    """Extract the 32-byte nonce from Apple OID 1.2.840.113635.100.8.2 (Sequence -> [1] -> OctetString)."""
    try:
        ext = cert.extensions.get_extension_for_oid(APPLE_NONCE_EXTENSION_OID)
    except x509.ExtensionNotFound as exc:
        raise AttestationError(
            "Apple nonce extension missing from credential certificate"
        ) from exc

    raw = ext.value.value  # UnrecognizedExtension raw DER bytes
    seq_tag, seq_val, end = _read_der_tlv(raw, 0)
    if seq_tag != 0x30 or end != len(raw):
        raise AttestationError("Malformed Apple nonce ASN.1 SEQUENCE")
    ctx_tag, ctx_val, _ = _read_der_tlv(seq_val, 0)
    if ctx_tag != 0xA1:
        raise AttestationError("Malformed Apple nonce ASN.1 [1] tag")
    oct_tag, nonce_bytes, _ = _read_der_tlv(ctx_val, 0)
    if oct_tag != 0x04 or len(nonce_bytes) != 32:
        raise AttestationError("Malformed Apple nonce OCTET STRING")
    return nonce_bytes


SUPPORTED_ATTEST_CREDENTIAL_CURVES: tuple[type[ec.EllipticCurve], ...] = (ec.SECP256R1,)


def _verify_asymmetric_signature(
    pub_key: Any,
    signature: bytes,
    payload: bytes,
    hash_alg: Optional[hashes.HashAlgorithm] = None,
) -> None:
    """Algorithm-agile signature verification dispatch for App Attest X.509 chains and assertions."""
    resolved_hash = hash_alg or hashes.SHA256()
    if isinstance(pub_key, ec.EllipticCurvePublicKey):
        pub_key.verify(signature, payload, ec.ECDSA(resolved_hash))
        return
    if isinstance(pub_key, ed25519.Ed25519PublicKey):
        pub_key.verify(signature, payload)
        return
    raise AttestationError(
        f"Unsupported public key algorithm in App Attest verification: {type(pub_key).__name__}"
    )


def _verify_cert_signature(
    child: x509.Certificate, issuer: x509.Certificate, now: datetime
) -> None:
    if now < child.not_valid_before_utc or now > child.not_valid_after_utc:
        raise AttestationError("Attestation certificate is expired or not yet valid")
    if child.issuer != issuer.subject:
        raise AttestationError("Attestation certificate issuer mismatch")
    pub = issuer.public_key()
    sig_hash = child.signature_hash_algorithm or hashes.SHA256()
    try:
        _verify_asymmetric_signature(
            pub, child.signature, child.tbs_certificate_bytes, sig_hash
        )
    except InvalidSignature as exc:
        raise AttestationError("Certificate signature verification failed") from exc


def _expected_app_id(
    team_id: Optional[str] = None, bundle_id: Optional[str] = None
) -> str:
    resolved_team = (team_id if team_id is not None else settings.apple_team_id).strip()
    resolved_bundle = (
        bundle_id if bundle_id is not None else settings.ios_bundle_id
    ).strip()
    if not resolved_team or not resolved_bundle:
        raise AttestationError(
            "APPLE_TEAM_ID and IOS_BUNDLE_ID must be configured on server"
        )
    return f"{resolved_team}.{resolved_bundle}"


def verify_apple_attestation(
    *,
    key_id: str,
    challenge: str,
    attestation_b64: str,
    team_id: Optional[str] = None,
    bundle_id: Optional[str] = None,
    allow_sandbox: Optional[bool] = None,
    root_ca_pem: bytes = APPLE_APP_ATTEST_ROOT_CA_PEM,
    now: Optional[datetime] = None,
) -> VerifiedAttestation:
    """Verify an Apple DCAppAttestService attestationObject and extract the EC P-256 public key."""
    app_id = _expected_app_id(team_id=team_id, bundle_id=bundle_id)
    sandbox_ok = (
        settings.ios_allow_sandbox_attest if allow_sandbox is None else allow_sandbox
    )
    check_time = now or datetime.now(timezone.utc)

    key_id_bytes = decode_b64_flexible(key_id)
    if len(key_id_bytes) != 32:
        raise AttestationError("Invalid keyId length (expected 32-byte SHA-256 digest)")

    raw_cbor = decode_b64_flexible(attestation_b64)
    decoded = decode_cbor(raw_cbor)
    if not isinstance(decoded, dict):
        raise AttestationError("Attestation CBOR root must be a map")

    if decoded.get("fmt") != "apple-appattest":
        raise AttestationError(f"Unsupported attestation fmt: {decoded.get('fmt')}")

    att_stmt = decoded.get("attStmt")
    auth_data = decoded.get("authData")
    if not isinstance(att_stmt, dict) or not isinstance(auth_data, (bytes, bytearray)):
        raise AttestationError("Missing attStmt or authData in attestationObject")
    auth_data_bytes = bytes(auth_data)

    x5c = att_stmt.get("x5c")
    if (
        not isinstance(x5c, list)
        or len(x5c) < 2
        or not all(isinstance(c, (bytes, bytearray)) for c in x5c)
    ):
        raise AttestationError("Invalid x5c certificate chain in attStmt")

    try:
        certs = [x509.load_der_x509_certificate(bytes(der)) for der in x5c]
        root_ca = x509.load_pem_x509_certificate(root_ca_pem)
    except Exception as exc:
        raise AttestationError(f"Failed to parse X.509 certificates: {exc}") from exc

    if (
        check_time < root_ca.not_valid_before_utc
        or check_time > root_ca.not_valid_after_utc
    ):
        raise AttestationError("Pinned Apple Root CA is outside validity window")

    # Verify leaf -> intermediate(s) -> pinned Apple App Attest Root CA
    for idx in range(len(certs) - 1):
        _verify_cert_signature(certs[idx], certs[idx + 1], check_time)
    _verify_cert_signature(certs[-1], root_ca, check_time)

    cred_cert = certs[0]

    # Step 4: Verify nonce == SHA256(authData || SHA256(challenge))
    client_data_hash = hashlib.sha256(challenge.encode("utf-8")).digest()
    expected_nonce = hashlib.sha256(auth_data_bytes + client_data_hash).digest()
    cert_nonce = extract_apple_cert_nonce(cred_cert)
    if not secrets.compare_digest(cert_nonce, expected_nonce):
        raise AttestationError("Attestation certificate nonce mismatch")

    # Step 5: Verify SHA256(uncompressed_public_key_bytes) == keyId
    pub_key = cred_cert.public_key()
    if not isinstance(pub_key, ec.EllipticCurvePublicKey) or not isinstance(
        pub_key.curve, SUPPORTED_ATTEST_CREDENTIAL_CURVES
    ):
        raise AttestationError("Credential certificate must contain an EC P-256 key")
    uncompressed_point = pub_key.public_bytes(
        encoding=serialization.Encoding.X962,
        format=serialization.PublicFormat.UncompressedPoint,
    )
    if not secrets.compare_digest(
        hashlib.sha256(uncompressed_point).digest(), key_id_bytes
    ):
        raise AttestationError("keyId does not match credential public key digest")

    # Step 6: Parse WebAuthn authenticatorData (rpIdHash[32] | flags[1] | signCount[4] | aaguid[16] | credIdLen[2] | credId[32] ...)
    if len(auth_data_bytes) < 37 + 18 + 32:
        raise AttestationError("Authenticator data is truncated")

    rp_id_hash = auth_data_bytes[:32]
    expected_rp_hash = hashlib.sha256(app_id.encode("utf-8")).digest()
    if not secrets.compare_digest(rp_id_hash, expected_rp_hash):
        raise AttestationError("rpIdHash does not match configured TeamID.BundleID")

    sign_count = struct.unpack(">I", auth_data_bytes[33:37])[0]
    if sign_count != 0:
        raise AttestationError(
            f"Initial attestation signCount must be 0, got {sign_count}"
        )

    aaguid = auth_data_bytes[37:53]
    if aaguid == AAGUID_PRODUCTION:
        env_name = "production"
    elif aaguid == AAGUID_SANDBOX and sandbox_ok:
        env_name = "sandbox"
    else:
        raise AttestationError("Untrusted or disallowed App Attest AAGUID environment")

    cred_id_len = struct.unpack(">H", auth_data_bytes[53:55])[0]
    cred_id = auth_data_bytes[55 : 55 + cred_id_len]
    if not secrets.compare_digest(cred_id, key_id_bytes):
        raise AttestationError("attestedCredentialData credentialId mismatch")

    public_key_pem = pub_key.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")

    return VerifiedAttestation(
        key_id=key_id.strip(),
        public_key_pem=public_key_pem,
        environment=env_name,
        app_id=app_id,
        sign_count=0,
    )


def verify_apple_assertion(
    *,
    public_key_pem: str,
    stored_sign_count: int,
    challenge: str,
    assertion_b64: str,
    expected_app_id: Optional[str] = None,
    client_data_bytes: Optional[bytes] = None,
) -> int:
    """Verify an Apple DCAppAttestService generateAssertion object and return the new sign_count."""
    app_id = expected_app_id or _expected_app_id()
    decoded = decode_cbor(decode_b64_flexible(assertion_b64))
    if not isinstance(decoded, dict):
        raise AttestationError("Assertion CBOR root must be a map")

    auth_data = decoded.get("authenticatorData")
    signature = decoded.get("signature")
    if not isinstance(auth_data, (bytes, bytearray)) or not isinstance(
        signature, (bytes, bytearray)
    ):
        raise AttestationError("Assertion missing authenticatorData or signature")
    auth_data_bytes = bytes(auth_data)
    if len(auth_data_bytes) < 37:
        raise AttestationError("Assertion authenticatorData is truncated")

    rp_id_hash = auth_data_bytes[:32]
    expected_rp_hash = hashlib.sha256(app_id.encode("utf-8")).digest()
    if not secrets.compare_digest(rp_id_hash, expected_rp_hash):
        raise AttestationError("Assertion rpIdHash mismatch")

    new_sign_count = struct.unpack(">I", auth_data_bytes[33:37])[0]
    if new_sign_count <= stored_sign_count:
        raise AttestationError(
            f"Assertion replay detected (sign_count {new_sign_count} <= {stored_sign_count})"
        )

    effective_client_data = (
        client_data_bytes
        if client_data_bytes is not None
        else json.dumps({"challenge": challenge}, separators=(",", ":")).encode("utf-8")
    )
    client_data_hash = hashlib.sha256(effective_client_data).digest()
    nonce = hashlib.sha256(auth_data_bytes + client_data_hash).digest()

    pub_key = serialization.load_pem_public_key(public_key_pem.encode("utf-8"))
    try:
        _verify_asymmetric_signature(pub_key, bytes(signature), nonce, hashes.SHA256())
    except InvalidSignature as exc:
        raise AttestationError("Assertion ECDSA signature invalid") from exc

    return new_sign_count


async def issue_attest_challenge() -> str:
    """Generate and store a single-use 2-minute challenge nonce in Redis."""
    challenge = secrets.token_urlsafe(32)
    redis = get_redis()
    key = f"{settings.redis_cache_key_prefix}attest_nonce:{challenge}"
    await redis.setex(key, ATTEST_CHALLENGE_TTL_SECONDS, "1")
    return challenge


async def consume_attest_challenge(challenge: str) -> bool:
    """Atomically consume a challenge nonce from Redis (single-use)."""
    cleaned = (challenge or "").strip()
    if not cleaned or len(cleaned) > 128:
        return False
    redis = get_redis()
    key = f"{settings.redis_cache_key_prefix}attest_nonce:{cleaned}"
    getdel = getattr(redis, "getdel", None)
    if callable(getdel):
        val = await getdel(key)
    else:
        val = await redis.eval(_CONSUME_NONCE_LUA, 1, key)
    return val is not None


async def verify_turnstile_token(
    token: str,
    *,
    remote_ip: Optional[str] = None,
    allowed_hostnames: Optional[set[str]] = None,
) -> str:
    """Verify a Cloudflare Turnstile response token via /siteverify and return verified hostname."""
    secret = (settings.turnstile_secret_key or "").strip()
    if not secret:
        raise AttestationError("TURNSTILE_SECRET_KEY is not configured")
    if not token or not token.strip():
        raise AttestationError("Missing Turnstile token")

    form_data: dict[str, str] = {
        "secret": secret,
        "response": token.strip(),
    }
    if remote_ip:
        form_data["remoteip"] = remote_ip

    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.post(TURNSTILE_VERIFY_URL, data=form_data)
    except httpx.HTTPError as exc:
        raise AttestationError(f"Turnstile verification unavailable: {exc}") from exc

    if resp.status_code != 200:
        raise AttestationError(f"Turnstile siteverify HTTP {resp.status_code}")

    body = resp.json()
    if not isinstance(body, dict) or not body.get("success"):
        codes = body.get("error-codes") if isinstance(body, dict) else None
        raise AttestationError(f"Turnstile challenge rejected: {codes}")

    hostname = str(body.get("hostname") or "").strip().lower()
    if allowed_hostnames and hostname not in allowed_hostnames:
        raise AttestationError(f"Turnstile hostname '{hostname}' is not allowed")
    return hostname or "kitabim.ai"
