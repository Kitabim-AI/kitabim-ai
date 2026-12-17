# Backend Authentication

## Overview
Authentication and authorization subsystem providing HMAC JWT lifecycle management (`HS384` default with `HS256`/`HS384`/`HS512` rotation agility across access, refresh, download, client attestation, and web clearance tokens), Apple `DCAppAttestService` and Cloudflare Turnstile client attestation, native iOS Google/Apple OIDC ID-token verification, FastAPI security dependencies with multi-tier caching (in-process LRU, Redis, and PostgreSQL), role-based access control (RBAC), UserCheck signup domain gating, and OAuth 2.0 state/provider handlers.

## Interface
- `[__init__.py:create_access_token]`: `(user: User) -> str`
- `[__init__.py:create_refresh_token]`: `(user: User) -> tuple[str, str]`
- `[__init__.py:create_download_token]`: `(user: User, book_id: str, expire_seconds: int = 120) -> str`
- `[__init__.py:decode_jwt]`: `(token: str, expected_type: str = 'access') -> dict[str, Any]`
- `[__init__.py:get_current_user]`: `async (user: Optional[User]) -> User`
- `[__init__.py:get_current_user_optional]`: `async (credentials, db) -> Optional[User]`
- `[__init__.py:require_role]`: `(*allowed_roles: UserRole) -> Callable`
- `[__init__.py:require_admin]`: Dependency requiring `UserRole.ADMIN`
- `[__init__.py:require_editor]`: Dependency requiring `UserRole.ADMIN` or `UserRole.EDITOR`
- `[__init__.py:require_reader]`: Dependency requiring `UserRole.ADMIN`, `UserRole.EDITOR`, or `UserRole.READER`
- `[dependencies.py:user_lru_cache]`: In-process `LocalLRUCache` instance (maxsize=1000, TTL `settings.cache_ttl_user_profile`)
- `[dependencies.py:security]`: `HTTPBearer(auto_error=False)` allowing guest and authenticated access
- `[dependencies.py:get_current_user_optional]`: Resolves authenticated `User` across LRU, Redis, and DB, or `None` for unauthenticated guests
- `[dependencies.py:get_current_user]`: Enforces authentication and raises HTTP 401 if unauthenticated
- `[jwt_handler.py:ALLOWED_HMAC_JWT_ALGORITHMS]`: Allowed symmetric HMAC JWT algorithms (`("HS256", "HS384", "HS512")`) preventing asymmetric/HMAC algorithm confusion
- `[jwt_handler.py:TokenError]`: Base exception for JWT operations
- `[jwt_handler.py:TokenExpiredError]`: Exception raised on token expiration
- `[jwt_handler.py:TokenInvalidError]`: Exception raised on signature or token structure mismatch
- `[jwt_handler.py:create_access_token]`: Signs short-lived access JWT (expiry `settings.jwt_access_token_expire_minutes`)
- `[jwt_handler.py:create_refresh_token]`: Signs long-lived refresh JWT (expiry `settings.jwt_refresh_token_expire_days`) returning `(token, jti)`
- `[jwt_handler.py:create_download_token]`: Signs short-lived (default 120s) file download JWT scoped to `book_id`
- `[jwt_handler.py:create_client_attest_token]`: Signs short-lived attested client JWT (`type='client_attest'`) bound to a verified Apple App Attest `key_id`
- `[jwt_handler.py:create_web_clearance_token]`: Signs 24-hour Web Turnstile clearance JWT (`type='web_clearance'`) bound to the verified hostname
- `[jwt_handler.py:decode_jwt]`: Validates JWT signature with active/historical key identifier (`kid`) across `ALLOWED_HMAC_JWT_ALGORITHMS` and enforces matching `type` claim
- `[jwt_handler.py:validate_jwt_secret]`: Validates symmetric HMAC algorithm (`HS256`/`HS384`/`HS512`) and >=256-bit secret entropy (minimum 32 chars, or 64 chars if hex-encoded)
- `[app_attest.py:AttestationError]` / `[app_attest.py:VerifiedAttestation]`: Exception and verified attestation result for Apple App Attest and Cloudflare Turnstile
- `[app_attest.py:issue_attest_challenge]` / `[app_attest.py:consume_attest_challenge]`: Issues and atomically consumes single-use 120s Redis challenge nonces via Lua `GET`+`DEL`
- `[app_attest.py:verify_apple_attestation]` / `[app_attest.py:verify_apple_assertion]`: Verifies Apple `DCAppAttestService` X.509 certificate chains, nonce OIDs, COSE public keys, and monotonic counter assertions via centralized `_verify_asymmetric_signature` (`SUPPORTED_ATTEST_CREDENTIAL_CURVES`)
- `[app_attest.py:verify_turnstile_token]`: Verifies Cloudflare Turnstile tokens and hostnames against `challenges.cloudflare.com/turnstile/v0/siteverify`
- `[mobile_id_tokens.py:MobileTokenVerificationError]` / `[mobile_id_tokens.py:VerifiedMobileIdentity]`: Exception and normalized identity payload for native mobile OIDC sign-in
- `[mobile_id_tokens.py:verify_google_id_token]` / `[mobile_id_tokens.py:verify_apple_identity_token]`: Verifies native iOS Google and Sign in with Apple JWTs against cached JWKS endpoints using `settings.oidc_algorithms` (default `RS256,ES256`)
- `[oauth_providers.py:OAuthState]`: Dataclass for CSRF state, nonce, PKCE `code_verifier`, and base64url-encoded `redirect_uri`
- `[oauth_providers.py:GoogleUserInfo]`: Dataclass containing parsed Google profile fields
- `[oauth_providers.py:get_google_auth_url]`: Generates Google OAuth consent screen URL
- `[oauth_providers.py:exchange_code_for_tokens]`: Exchanges OAuth authorization code with Google token endpoint
- `[oauth_providers.py:get_google_user_info]`: Retrieves verified profile from Google UserInfo endpoint
- `[oauth_providers.py:validate_oauth_config]`: Validates Google client ID and secret configuration
- `[oauth_providers.py:get_admin_emails_list]`: Parses comma-separated `settings.admin_emails`
- `[oauth_providers.py:create_oauth_state_token]`: Encodes `OAuthState` into a 10-minute signed JWT
- `[oauth_providers.py:decode_oauth_state_token]`: Decodes and verifies state JWT, returning `None` if invalid
- `[oauth_providers.py:is_admin_email]`: Checks if an email is configured for automatic admin promotion
- `[oauth_providers.py:PLACEHOLDER_EMAIL_DOMAINS]`: Frozenset of synthetic placeholder domains (`facebook.placeholder`, `twitter.placeholder`, `instagram.placeholder`, `apple.placeholder`)
- `[oauth_providers.py:is_placeholder_email]`: Checks whether an email uses a synthetic OAuth placeholder domain (across all providers when `provider=None`, or matching a specific provider)
- `[email_domain_guard.py:DomainGateDecision]`: Frozen dataclass describing signup email-domain gate verdict (`status`, `reason`, `domain`, `root_domain`, `cache_status`)
- `[email_domain_guard.py:VERIFIED_CONSUMER_ALLOWLIST]`: Frozenset of major consumer email domains bypassing external lookups when `email_verified=True`
- `[email_domain_guard.py:validate_usercheck_config]`: Validates `USERCHECK_API_KEY` is present and non-placeholder when `USERCHECK_ENABLED=True`
- `[email_domain_guard.py:probe_usercheck_status]`: Calls UserCheck's 0-credit `GET /status` endpoint at startup to verify API key validity and log remaining monthly credits
- `[email_domain_guard.py:evaluate_signup_email_domain]`: DB-free pre-signup email domain gate enforcing placeholder/admin bypasses, IDNA/syntax validation, `auth_blocked_email_domains` suffix matching, verified consumer allowlisting, `publicsuffix2` `eTLD+1` asymmetric Redis caching, `1 req/sec` atomic Redis pacing, and fail-closed UserCheck `GET /domain/{domain}` verification
- Providers: [./providers/README.md](./providers/README.md) - Concrete OAuth 2.0 implementations for Google, Facebook, Twitter, and Instagram.

## Invariants
- `get_current_user_optional` checks 3 distinct storage tiers in order: in-process `user_lru_cache`, Redis cache (`cache_config.KEY_USER`), and PostgreSQL (`get_user_by_id`). Disabled accounts (`is_active=False`) immediately raise HTTP 401 (`[dependencies.py:get_current_user_optional]`).
- `create_access_token`, `create_refresh_token`, and `create_download_token` sign tokens using `settings.jwt_active_kid` from `settings.jwt_secrets` (raises `RuntimeError` if missing) and set specific `type` payload claims (`'access'`, `'refresh'`, `'download'`) (`[jwt_handler.py:create_access_token]`, `[jwt_handler.py:create_refresh_token]`, `[jwt_handler.py:create_download_token]`).
- `decode_jwt` validates token type against `expected_type` and raises `TokenExpiredError` on expiration or `TokenInvalidError` on signature or payload mismatch (`[jwt_handler.py:decode_jwt]`).
- `validate_jwt_secret` enforces symmetric HMAC algorithms (`HS256`/`HS384`/`HS512`) and requires secret keys to be at least 32 characters (64 if pure hex for >=256-bit Grover post-quantum entropy), raising `ValueError` on validation failure (`[jwt_handler.py:validate_jwt_secret]`).
- `OAuthState.from_cookie_value` and `decode_oauth_state_token` reject unknown `kid` headers without falling back to `jwt_active_kid`, and catch errors to return `None` rather than raising uncaught exceptions on malformed or expired tokens (`[oauth_providers.py:OAuthState.from_cookie_value]`, `[oauth_providers.py:decode_oauth_state_token]`).

## Side Effects
- Queries and caches user profiles in Redis (`cache_config.KEY_USER`) and the local in-process `user_lru_cache` (`[dependencies.py:get_current_user_optional]`).
- Performs outbound HTTPS requests via `httpx.AsyncClient` to `oauth2.googleapis.com`, `www.googleapis.com`, and `api.usercheck.com` (`/status` and `/domain/{domain}`) (`[oauth_providers.py:exchange_code_for_tokens]`, `[oauth_providers.py:get_google_user_info]`, `[email_domain_guard.py:probe_usercheck_status]`, `[email_domain_guard.py:evaluate_signup_email_domain]`).
- Reads and writes domain verdicts, upstream cooldown flags, and atomic `1 req/sec` pace locks in Redis (`usercheck:domain:*`, `usercheck:cooldown`, `usercheck:pace`) (`[email_domain_guard.py:evaluate_signup_email_domain]`).
- Emits structured error and warning logs on JWT signature failures and missing OAuth credentials (`[jwt_handler.py:decode_jwt]`, `[oauth_providers.py:validate_oauth_config]`).

## Verification
- Run: `pytest services/backend/tests`
