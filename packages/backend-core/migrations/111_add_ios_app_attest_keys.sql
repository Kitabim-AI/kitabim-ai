-- Migration 111: Add ios_app_attest_keys table for self-hosted Apple App Attest verification

CREATE TABLE IF NOT EXISTS ios_app_attest_keys (
    key_id VARCHAR(128) PRIMARY KEY,
    public_key_pem TEXT NOT NULL,
    sign_count BIGINT NOT NULL DEFAULT 0,
    environment VARCHAR(32) NOT NULL DEFAULT 'production',
    app_id VARCHAR(255) NOT NULL,
    is_revoked BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_asserted_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_ios_app_attest_keys_active
    ON ios_app_attest_keys (key_id)
    WHERE is_revoked = FALSE;
