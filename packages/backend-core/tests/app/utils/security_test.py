import pytest
from unittest.mock import patch
from app.utils.security import hash_ip_address, hash_ip_if_present


@pytest.fixture
def mock_settings():
    with patch("app.utils.security.settings") as m:
        m.ip_salt = "pepper"
        yield m


def test_hash_ip_address_with_salt(mock_settings):
    ip = "1.2.3.4"
    h1 = hash_ip_address(ip)
    assert len(h1) == 16

    mock_settings.ip_salt = "salt2"
    h2 = hash_ip_address(ip)
    assert h2 != h1


def test_hash_ip_address_no_salt():
    with patch("app.utils.security.settings") as m:
        m.ip_salt = None
        ip = "1.2.3.4"
        h = hash_ip_address(ip)
        assert len(h) == 16


def test_hash_ip_if_present():
    assert hash_ip_if_present(None) is None
    assert hash_ip_if_present("5.6.7.8") is not None


def test_hash_ip_address_empty():
    assert hash_ip_address("") == ""
    assert hash_ip_address(None) == ""


def test_build_db_ssl_context():
    import ssl
    from app.db import session as db_session

    with patch.object(db_session, "settings") as m:
        m.db_ssl_mode = ""
        m.db_ssl_root_cert = ""
        m.db_ssl_cert = ""
        m.db_ssl_key = ""
        assert db_session.build_db_ssl_context() is None

        m.db_ssl_mode = "require"
        ctx = db_session.build_db_ssl_context()
        assert isinstance(ctx, ssl.SSLContext)
        assert ctx.check_hostname is False
        assert ctx.verify_mode == ssl.CERT_NONE
        assert ctx.minimum_version == ssl.TLSVersion.TLSv1_2

        m.db_ssl_mode = "verify-ca"
        with pytest.raises(ValueError, match="DB_SSL_ROOT_CERT must be set"):
            db_session.build_db_ssl_context()

        m.db_ssl_mode = "verify-full"
        ctx_full = db_session.build_db_ssl_context()
        assert isinstance(ctx_full, ssl.SSLContext)
        if hasattr(ssl, "VERIFY_X509_STRICT"):
            assert (ctx_full.verify_flags & ssl.VERIFY_X509_STRICT) != 0

        m.db_ssl_mode = "verify-ca"
        m.db_ssl_root_cert = "/fake/server-ca.pem"
        fake_ctx = ssl.create_default_context(ssl.Purpose.SERVER_AUTH)
        with patch.object(ssl, "create_default_context", return_value=fake_ctx):
            ctx_ca = db_session.build_db_ssl_context()
        assert ctx_ca is fake_ctx
        assert ctx_ca.check_hostname is False
        assert ctx_ca.verify_mode == ssl.CERT_REQUIRED
        if hasattr(ssl, "VERIFY_X509_STRICT"):
            assert (ctx_ca.verify_flags & ssl.VERIFY_X509_STRICT) == 0

        m.db_ssl_root_cert = ""
        m.db_ssl_mode = "invalid-mode"
        with pytest.raises(ValueError, match="Unsupported DB_SSL_MODE"):
            db_session.build_db_ssl_context()
