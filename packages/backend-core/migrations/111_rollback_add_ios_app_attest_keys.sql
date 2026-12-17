-- Rollback Migration 111: Drop ios_app_attest_keys table

DROP INDEX IF EXISTS idx_ios_app_attest_keys_active;
DROP TABLE IF EXISTS ios_app_attest_keys;
