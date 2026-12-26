# `feature/android-integrity` — Google Play Integrity Attestation & Library UI Fixes

Adds server-side **Google Play Integrity** attestation for the Android mobile app under `enforce_app_id` Channel 1, alongside targeted transliteration fixes for the Library Continue Reading shelf, Reading History tab, Hero Spotlight title, and Bookmarks cover alt text.

## Android Play Integrity (`POST /api/attest/android/verify`)

- **Configuration:** Added `ANDROID_PACKAGE_NAME` and optional `ANDROID_ALLOW_DEV_ATTEST` (default `false`) in [`.env.template`](../../../.env.template) and `packages/backend-core/app/core/config.py`.
- **Dev mode (`ANDROID_ALLOW_DEV_ATTEST=true`):** Mirrors `IOS_ALLOW_SANDBOX_ATTEST`. Still requires a genuine Google-decoded token matching `requestPackageName`, `appIntegrity.packageName` (when present), single-use SHA-256 `requestHash`, and timestamp freshness, while temporarily relaxing `appRecognitionVerdict`, `deviceRecognitionVerdict` (including missing/emulator verdicts), and `appLicensingVerdict`. Logs a `WARNING` (`"Play Integrity accepted under dev mode"`) with the actual verdicts whenever dev mode bypasses strict enforcement. Set back to `false` before production launch.
- **Dependency:** Added `google-auth[requests]>=2.29` to [`services/backend/requirements.txt`](../../../services/backend/requirements.txt).
- **Verifier module:** Added [`services/backend/auth/android_integrity.py`](../../../services/backend/auth/android_integrity.py):
  - Validates Android `applicationId` syntax (`is_valid_package_name`).
  - Fetches Play Integrity OAuth access tokens (`https://www.googleapis.com/auth/playintegrity`) via cached ADC credentials with bounded refresh timeout (`5.0s`) and resets cache on HTTP `401`.
  - Calls `https://playintegrity.googleapis.com/v1/{package}:decodeIntegrityToken` (`10.0s` timeout, `follow_redirects=False`).
  - Verifies `requestPackageName`, constant-time SHA-256 `requestHash` bound to the single-use challenge, timestamp freshness (`-5s` skew to `120s` age), `appRecognitionVerdict == "PLAY_RECOGNIZED"`, `appIntegrity.packageName`, `"MEETS_DEVICE_INTEGRITY"`, and `appLicensingVerdict == "LICENSED"`.
- **API endpoint:** Added `POST /api/attest/android/verify` (`10/minute` rate limit) in [`services/backend/api/endpoints/attest_router.py`](../../../services/backend/api/endpoints/attest_router.py):
  - Accepts `challenge` (43-char base64url nonce) and `integrityToken` (`16..32768` chars).
  - Consumes the single-use challenge atomically, calls `verify_integrity(...)` with an `18s` timeout, and mints a `client="android"` JWT (`{"clientToken", "expiresIn"}`).
  - Returns `503` when unconfigured/misconfigured or upstream Google verification fails, `400` on invalid/expired challenge, and `403` on rejected integrity verdicts.
- **Middleware enforcement:** Updated `enforce_app_id` Channel 1 in [`services/backend/main.py`](../../../services/backend/main.py) to accept `client="android"` `X-Kitabim-Client-Token` JWTs when `settings.android_package_name` is set and matches `payload["sub"]`.
- **Tests:** Added [`services/backend/tests/auth/android_integrity_test.py`](../../../services/backend/tests/auth/android_integrity_test.py).

## Library UI Transliteration Fixes

- [`apps/frontend/src/components/library/LibraryDiscoverView.tsx`](../../../apps/frontend/src/components/library/LibraryDiscoverView.tsx): Converts Continue Reading shelf titles for ULY/Cyrillic via `convertUyghurForDisplay(..., { titleCase: true })`, and removes `uyghur-text` on Hero Spotlight `<h1>` and Continue Reading badge/progress/resume labels in LTR scripts.
- [`apps/frontend/src/components/library/ReadingHistoryTab.tsx`](../../../apps/frontend/src/components/library/ReadingHistoryTab.tsx): Converts titles and authors for ULY/Cyrillic and drops `uyghur-text` on the last-read page badge in LTR scripts.
- [`apps/frontend/src/components/library/BookmarksTab.tsx`](../../../apps/frontend/src/components/library/BookmarksTab.tsx): Converts cover image `alt` text for ULY/Cyrillic.
