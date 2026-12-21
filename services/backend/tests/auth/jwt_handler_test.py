import pytest
from datetime import datetime, timezone, timedelta
import jwt
from app.core.config import Settings
from app.models.user import UserRole
from auth.jwt_handler import (
    create_access_token,
    decode_jwt,
    validate_jwt_secret,
    TokenInvalidError,
)
import auth.jwt_handler


class DummyUser:
    def __init__(self, id, email, display_name, role):
        self.id = id
        self.email = email
        self.display_name = display_name
        self.role = role


def test_jwt_rotation_handling(monkeypatch):
    # Instantiate Settings with keyword arguments directly bypassing defaults
    test_settings = Settings(
        jwt_active_kid="v2",
        jwt_secret_key="legacy_jwt_secret_key_minimum_32_chars_long",
        jwt_rotation_secrets="v1:legacy_jwt_secret_key_minimum_32_chars_long,v2:new_jwt_secret_key_minimum_32_chars_long",
    )
    monkeypatch.setattr(auth.jwt_handler, "settings", test_settings)

    # Verify parsing logic of settings.jwt_secrets
    assert test_settings.jwt_active_kid == "v2"
    assert (
        test_settings.jwt_secrets["v1"] == "legacy_jwt_secret_key_minimum_32_chars_long"
    )
    assert test_settings.jwt_secrets["v2"] == "new_jwt_secret_key_minimum_32_chars_long"

    user = DummyUser(
        id="user-123",
        email="test@example.com",
        display_name="Test User",
        role=UserRole.READER,
    )

    # 1. Generate token using current active key (v2)
    token = create_access_token(user)

    # Verify kid is v2 in the header
    header = jwt.get_unverified_header(token)
    assert header["kid"] == "v2"

    # Decode using decode_jwt (uses v2 secret because kid is v2)
    payload = decode_jwt(token, expected_type="access")
    assert payload["sub"] == "user-123"

    # 2. Simulate token generated with legacy key (v1)
    # manually encode a token signed with the old secret but with kid="v1"
    legacy_payload = {
        "sub": "user-123",
        "email": "test@example.com",
        "role": "reader",
        "display_name": "Test User",
        "type": "access",
        "iat": datetime.now(timezone.utc),
        "exp": datetime.now(timezone.utc) + timedelta(minutes=10),
    }
    legacy_token = jwt.encode(
        legacy_payload,
        test_settings.jwt_secrets["v1"],
        algorithm=test_settings.jwt_algorithm,
        headers={"kid": "v1"},
    )

    # Verify we can decode the old token with kid="v1" successfully even when active kid is v2
    legacy_decoded = decode_jwt(legacy_token, expected_type="access")
    assert legacy_decoded["sub"] == "user-123"

    # 3. Verify fallback behavior for missing kid or unknown kid (defaults to jwt_secret_key)
    no_kid_token = jwt.encode(
        legacy_payload,
        test_settings.jwt_secret_key,
        algorithm=test_settings.jwt_algorithm,
    )
    no_kid_decoded = decode_jwt(no_kid_token, expected_type="access")
    assert no_kid_decoded["sub"] == "user-123"

    # 4. Verify invalid kid fails if secret is different
    invalid_kid_token = jwt.encode(
        legacy_payload,
        "some_other_secret_minimum_32_chars_long",
        algorithm=test_settings.jwt_algorithm,
        headers={"kid": "unknown_kid"},
    )
    with pytest.raises(TokenInvalidError):
        decode_jwt(invalid_kid_token, expected_type="access")


def test_validate_jwt_secrets_config(monkeypatch):
    # Valid secrets
    test_settings = Settings(
        jwt_secret_key="secret_must_be_at_least_32_chars_long",
        jwt_rotation_secrets="v1:secret_must_be_at_least_32_chars_long",
    )
    monkeypatch.setattr(auth.jwt_handler, "settings", test_settings)
    validate_jwt_secret()  # Should not raise any error

    # Invalid secrets - too short
    test_settings_invalid = Settings(
        jwt_secret_key="short", jwt_rotation_secrets="v1:short"
    )
    monkeypatch.setattr(auth.jwt_handler, "settings", test_settings_invalid)
    with pytest.raises(ValueError) as exc:
        validate_jwt_secret()
    assert "at least 32 characters" in str(exc.value)

    # Low-entropy 32-char hex secret (<256 bits entropy -> <128-bit Grover post-quantum security)
    test_settings_weak_hex = Settings(jwt_secret_key="a" * 32, jwt_rotation_secrets="")
    monkeypatch.setattr(auth.jwt_handler, "settings", test_settings_weak_hex)
    with pytest.raises(ValueError, match="at least 64 hex characters"):
        validate_jwt_secret()

    # Valid 64-char hex secret (256 bits) + HS384 algorithm rotation decoding HS256 legacy tokens
    hs384_settings = Settings(
        jwt_secret_key="a" * 64,
        jwt_algorithm="HS384",
        jwt_active_kid="v1",
        jwt_rotation_secrets="",
    )
    monkeypatch.setattr(auth.jwt_handler, "settings", hs384_settings)
    validate_jwt_secret()
    user = DummyUser("u-pqc", "pqc@example.com", "PQC", UserRole.READER)
    hs384_token = create_access_token(user)
    assert jwt.get_unverified_header(hs384_token)["alg"] == "HS384"
    assert decode_jwt(hs384_token, expected_type="access")["sub"] == "u-pqc"

    legacy_hs256 = jwt.encode(
        {
            "sub": "u-legacy",
            "type": "access",
            "iat": datetime.now(timezone.utc),
            "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
        },
        "a" * 64,
        algorithm="HS256",
        headers={"kid": "v1"},
    )
    assert decode_jwt(legacy_hs256, expected_type="access")["sub"] == "u-legacy"

    # Tightening JWT_ALLOWED_ALGORITHMS to HS384 rejects legacy HS256 tokens
    strict_hs384 = Settings(
        jwt_secret_key="a" * 64,
        jwt_algorithm="HS384",
        jwt_allowed_algorithms="HS384",
        jwt_active_kid="v1",
        jwt_rotation_secrets="",
    )
    monkeypatch.setattr(auth.jwt_handler, "settings", strict_hs384)
    validate_jwt_secret()
    with pytest.raises(TokenInvalidError):
        decode_jwt(legacy_hs256, expected_type="access")

    # Misconfigured JWT_ALLOWED_ALGORITHMS fails validation
    bad_allowed = Settings(
        jwt_secret_key="a" * 64,
        jwt_algorithm="HS384",
        jwt_allowed_algorithms="HS384,RS256",
        jwt_rotation_secrets="",
    )
    monkeypatch.setattr(auth.jwt_handler, "settings", bad_allowed)
    with pytest.raises(ValueError, match="Unsupported JWT_ALLOWED_ALGORITHMS"):
        validate_jwt_secret()

    # OIDC_ALLOWED_ALGORITHMS validation rejects symmetric or none algorithms
    import auth.mobile_id_tokens as mobile_id_tokens

    good_oidc = Settings(oidc_allowed_algorithms="RS256,ES256")
    monkeypatch.setattr(mobile_id_tokens, "settings", good_oidc)
    assert mobile_id_tokens.validate_oidc_algorithms() == ("RS256", "ES256")

    for bad_oidc_val in ("HS256", "RS256,none"):
        bad_oidc = Settings(oidc_allowed_algorithms=bad_oidc_val)
        monkeypatch.setattr(mobile_id_tokens, "settings", bad_oidc)
        with pytest.raises(ValueError, match="Unsupported OIDC_ALLOWED_ALGORITHMS"):
            mobile_id_tokens.validate_oidc_algorithms()
