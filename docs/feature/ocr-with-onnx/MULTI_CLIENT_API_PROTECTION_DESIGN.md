# Multi-Client API Protection & Attestation — Design Specification

**Branch:** `feature/ocr-with-onnx`  
**Status:** Design Proposed (Option 2 — Self-Hosted Multi-Client Gate)  
**Target Clients:** Web SPA (`apps/frontend`), Native iOS App, Local Desktop OCR CLI (`clients/kitabim-ocr`)  
**Estimated Recurring Cloud Cost:** \$0 / month (zero Firebase / zero new GCP services)

---

## 1. Problem Statement & Current Limitations

Today, Kitabim.AI gates API mutations using a single build-time shared secret (`SECURITY_APP_ID` sent via `X-Kitabim-App-Id`):

- **Backend gate:** `enforce_app_id` in [`services/backend/main.py`](../../../services/backend/main.py) rejects non-`GET`/`OPTIONS`/`HEAD` requests under `/api/` with `HTTP 403` unless `X-Kitabim-App-Id == settings.security_app_id`.
- **Deploy-time secret rotation:** [`deploy/gcp/scripts/deploy.sh`](../../../deploy/gcp/scripts/deploy.sh) and [`deploy/local/rebuild-and-restart.sh`](../../../deploy/local/rebuild-and-restart.sh) generate a new random 16-byte `SECURITY_APP_ID` on every deploy, inject it into Vite via `--build-arg VITE_SECURITY_APP_ID`, and `sed`-overwrite `clients/kitabim-ocr/.env` locally on the deployer's workstation.

### Why This Architecture Breaks Multi-Client Support

1. **Incompatible with iOS App Store lifecycles:** Multiple iOS versions (TestFlight + App Store releases) coexist on user devices for weeks. Rotating `SECURITY_APP_ID` on backend deploy immediately breaks every installed iOS client with `403 Forbidden`.
2. **Breaks open browser tabs & teammates' local CLIs:** Any user with `kitabim.ai` already open during a deploy holds the stale `VITE_SECURITY_APP_ID` in memory and hits `403` on their next chat, TTS, or bookmark mutation until hard reload. Likewise, `deploy.sh` only updates `clients/kitabim-ocr/.env` on the machine executing the deploy, breaking other teammates' OCR clients.
3. **Static secrets in public clients are not secret:** Even without rotation, `VITE_SECURITY_APP_ID` is visible in browser DevTools on first request, and static strings in an `.ipa` binary can be extracted trivially.
4. **Public `GET` APIs have zero client gating today:** `enforce_app_id` skips all `GET` requests, leaving bulk read endpoints—most notably `GET /api/dictionary/words-bundle` in [`dictionary_router.py`](../../../services/backend/api/endpoints/dictionary_router.py), which exports all ~1.5M Uyghur words unauthenticated—completely open to `curl` and scrapers.

---

## 2. Locked Design Decisions

A public browser SPA, a hardware-backed iOS app, and an internal staff CLI have fundamentally different trust models. Instead of sharing one static header, `enforce_app_id` is replaced by a unified **`verify_client`** middleware that accepts **three client-specific trust channels**:

| Decision Area | Choice | Rationale |
| :--- | :--- | :--- |
| **iOS Client Proof** | **Direct Apple App Attest (`DCAppAttestService`) → Short-lived `X-Kitabim-Client-Token` JWT** | Uses iPhone Secure Enclave hardware keys signed by Apple's App Attest CA (`<TeamID>.<BundleID>`). Zero secrets shipped in `.ipa`, survives all backend deploys, \$0/mo, zero Firebase SDKs. |
| **Web Browser Proof** | **`X-Kitabim-Client: web` + `Origin` / `Sec-Fetch-Site` + Cloudflare Turnstile Free (`HttpOnly` cookie)** | Custom header triggers CORS preflight (blocking cross-site CSRF). Silent Turnstile challenge mints a 24h `HttpOnly` clearance cookie with \$0 unlimited verifications and never breaks tabs on deploy. |
| **Local CLI (`kitabim-ocr`)** | **Authenticated Staff `Bearer` JWT (`admin` / `editor`) or Named Per-Worker `X-Kitabim-CLI-Key` (`worker:secret`)** | `kitabim-ocr` already sends staff `Bearer` tokens ([`api.py`](../../../clients/kitabim-ocr/kitabim_client/api.py)). Resolving named `worker:secret` keys in [`dependencies.py`](../../../services/backend/auth/dependencies.py) avoids 7-day OAuth expiry on headless runs, enables per-machine revocation, records per-worker `updated_by` provenance, and bypasses per-IP NAT rate limits. |
| **Parallel CLI Book Coordination** | **Redis Book Lease (`ocr_lease:{book_id}`) + `expectedOcrVersion` `409` Guard on `replace-ocr`** | Prevents 2+ local processes or machines (running the same or different `backfill` / `heal` / paragraph-heal passes) from picking the same `candidates[0]` book or overwriting newer `ocr_version` commits. |
| **Public `GET` Protection** | **Enforce `verify_client` on JSON `GET` + `POST/PUT/PATCH/DELETE`, exempting only browser navigation/asset routes** | Almost all SPA requests already go through `authFetch` ([`authService.ts`](../../../apps/frontend/src/services/authService.ts)). Narrow exemptions keep `<img>` covers, OAuth redirects, and `/api/share/*` working untouched. |
| **Outage Safety** | **Runtime kill-switches in `system_configs`** | `security_turnstile_enabled` and `security_enforce_get_attestation` can be toggled live in Admin System Configs without redeploying if an upstream provider degrades. |

---

## 3. Architecture & End-to-End Flows

### 3.1 Multi-Client Topology

```mermaid
flowchart LR
    subgraph Clients["Authorized Clients"]
        IOS["iOS App<br/>(Swift + DeviceCheck)"]
        APPLE["Apple App Attest CA"]
        WEB["Web Browser<br/>(React SPA · authFetch)"]
        CLI["kitabim-ocr CLI<br/>(Local Staff Tool)"]
    end

    CF["Cloudflare Turnstile<br/>(Silent siteverify)"]

    subgraph GCP["GCP Production (GCE VM + Cloud SQL)"]
        NGINX["Nginx :443<br/>(TLS + Proxy)"]

        subgraph Backend["FastAPI Backend (:8000)"]
            GATE["verify_client Middleware<br/>(GET + POST Gate)"]
            ATTEST["Attest Router<br/>(/api/attest/*)"]
            APIS["Kitabim Routers<br/>(/books, /chat, /tts, ...)"]
        end

        REDIS[("Redis<br/>(2m Nonces + slowapi)")]
        PG[("Cloud SQL PostgreSQL<br/>(ios_app_attest_keys + users)")]
    end

    IOS -. "1. attestKey (1x install)" .-> APPLE
    IOS -- "X-Kitabim-Client-Token (30m JWT)" --> NGINX
    WEB -- "Origin + X-Kitabim-Client: web<br/>+ Turnstile Cookie" --> NGINX
    CLI -- "Authorization: Bearer <staff JWT>" --> NGINX

    NGINX -- "/api/*" --> GATE
    GATE -. "2. Register / Assert" .-> ATTEST
    GATE -. "siteverify (1x / 24h)" .-> CF
    GATE -- "Allow" --> APIS

    ATTEST -- "Consume 2m nonce" --> REDIS
    ATTEST -- "Store/Verify EC pubkey + counter" --> PG
    APIS -- "Rate limits + cache" --> REDIS
    APIS -- "SQL" --> PG
```

### 3.2 Channel 1 — iOS `DCAppAttestService` Handshake & Renewal

Attestation runs **once per app install**; subsequent token refreshes use fast local Secure Enclave assertions (`generateAssertion`) with **no Apple network round-trip**:

```mermaid
sequenceDiagram
    participant iOS as iOS App (Secure Enclave)
    participant Apple as Apple App Attest Server
    participant API as FastAPI (/api/attest/*)
    participant Redis as Redis
    participant DB as PostgreSQL (ios_app_attest_keys)

    Note over iOS,DB: Phase A — One-Time Install Registration
    iOS->>iOS: keyId = DCAppAttestService.generateKey()
    iOS->>API: GET /api/attest/challenge
    API->>Redis: SET attest_nonce:<nonce> = 1 (EX 120)
    API-->>iOS: { challenge: "<nonce>" }
    iOS->>Apple: attestKey(keyId, SHA256(challenge))
    Apple-->>iOS: attestationObject (CBOR X.509 chain)
    iOS->>API: POST /api/attest/ios/register { keyId, challenge, attestationObject }
    API->>Redis: GETDEL attest_nonce:<nonce> (single-use)
    API->>API: Verify Apple Root CA + nonce + rpIdHash(TeamID.BundleID)
    API->>DB: INSERT ios_app_attest_keys (key_id, public_key_pem, sign_count=0)
    API-->>iOS: { clientToken: "<30m JWT>", expiresIn: 1800 }

    Note over iOS,DB: Phase B — Steady-State Requests & 30m Token Renewal
    iOS->>API: GET/POST /api/* (X-Kitabim-Client-Token: <JWT>)
    Note over API: Local PyJWT signature check (~0.1ms, 0 DB hits)
    API-->>iOS: 200 OK

    Note over iOS,DB: When clientToken nears expiry (< 2 min left)
    iOS->>API: GET /api/attest/challenge
    API-->>iOS: { challenge: "<nonce>" }
    iOS->>iOS: assertion = generateAssertion(keyId, SHA256(clientData))
    iOS->>API: POST /api/attest/ios/assert { keyId, challenge, assertion }
    API->>DB: Fetch pubkey & verify ECDSA sig + sign_count > stored_count
    API->>DB: UPDATE sign_count = new_count, last_asserted_at = NOW()
    API-->>iOS: { clientToken: "<fresh 30m JWT>", expiresIn: 1800 }
```

### 3.3 Channel 2 — Web Browser Silent Clearance Flow

```mermaid
sequenceDiagram
    participant Browser as Web SPA (kitabim.ai)
    participant CF as Cloudflare Turnstile Widget
    participant API as FastAPI (verify_client + /api/attest/web)

    Browser->>API: GET /api/config (exempt bootstrap)
    API-->>Browser: { ..., turnstileEnabled: true, turnstileSiteKey: "..." }
    alt No valid kitabim_web_clearance cookie yet
        Browser->>CF: Invisible background Turnstile execution (0 user clicks)
        CF-->>Browser: turnstile_response_token
        Browser->>API: POST /api/attest/web/turnstile { token } (X-Kitabim-Client: web)
        API->>CF: POST challenges.cloudflare.com/turnstile/v0/siteverify
        CF-->>API: { success: true, hostname: "kitabim.ai" }
        API-->>Browser: Set-Cookie: kitabim_web_clearance=<24h signed JWT>; HttpOnly; Secure; SameSite=Lax
    end
    Browser->>API: GET/POST /api/* via authFetch (X-Kitabim-Client: web + Cookie)
    API->>API: Verify X-Kitabim-Client + Origin/Sec-Fetch-Site + clearance cookie
    API-->>Browser: 200 OK
```

---

## 4. Detailed Component Specifications

### 4.1 Unified `verify_client` Middleware (`services/backend/main.py`)

Replaces `enforce_app_id`. Evaluates `/api/*` requests in fast, zero-I/O order:

1. **Always-exempt paths & preflights:**
   - `OPTIONS` and `HEAD` (CORS preflights and asset probes).
   - Browser navigation & direct asset routes that cannot attach custom headers:
     - `GET /api/covers/*` (`<img>` cover loads)
     - `GET /api/auth/{provider}/login` and `GET /api/auth/{provider}/callback` (OAuth browser redirects)
     - `GET /api/share/*` (OpenGraph scraper previews and deep-link redirects)
     - `GET /api/books/{book_id}/download` (already gated by short-lived `expected_type="download"` JWT in [`books_router.py`](../../../services/backend/api/endpoints/books_router.py))
     - `GET /api/config` and `GET /api/auth/health`
   - Bootstrap endpoints:
     - `/api/attest/*` (rate-limited via `slowapi` per IP)
     - `POST /api/auth/refresh` (protected by `kitabim_refresh_token` or refresh JWT)
     - `POST /api/auth/{provider}/token` (native mobile ID-token exchange, protected by Apple/Google signature verification + `X-Kitabim-Client-Token`)
2. **GET rollout flag:** If `request.method == "GET"` and `security_enforce_get_attestation` is `false` (Phase 1 rollout), allow through immediately.
3. **Trust Channel Evaluation (any one match passes):**
   - **Channel A — iOS Attested Client:**
     - Header `X-Kitabim-Client-Token` decodes via `decode_jwt(..., expected_type="client_attest")` with `client == "ios"`.
     - *Non-production / Simulator bypass:* If `settings.environment != "production"` and `settings.ios_attest_debug_token` is configured, accept `X-Kitabim-Debug-Token` via `secrets.compare_digest` (Xcode Simulator lacks hardware Secure Enclave).
   - **Channel B — Staff / Local `kitabim-ocr` Client:**
     - Valid `Authorization: Bearer <jwt>` where `decode_jwt(..., expected_type="access")` has `role in ("admin", "editor")`, **OR**
     - Header `X-Kitabim-CLI-Key` matches a named `worker_name:secret` entry in `settings.cli_api_keys` via constant-time `secrets.compare_digest` (sets `request.state.cli_worker_id = worker_name`).
     - *Shared-IP / NAT Rate-Limit Exemption:* Requests authenticated via Channel B bypass anonymous per-IP `slowapi` scraper throttles so 2+ parallel local processes on one machine (or multiple machines behind one office/home NAT IP) never trigger `429 Too Many Requests` during bulk page fetches or `replace-ocr` uploads.
   - **Channel C — Web Browser (`apps/frontend`):**
     - Header `X-Kitabim-Client == "web"`, **AND**
     - Origin check passes:
       - If `Origin` header is present: `Origin` must be in `allowed_origins`.
       - Else (same-origin `GET` where browsers omit `Origin`): `Sec-Fetch-Site` must be `"same-origin"`.
     - If `security_turnstile_enabled` is `true`: cookie `kitabim_web_clearance` (or header `X-Kitabim-Web-Clearance` while Turnstile bootstrap completes) decodes via `decode_jwt(..., expected_type="web_clearance")`.
4. **Failure response:** Log structured warning (`app.security`) with client IP, path, and method, and return `HTTP 403` (`{"detail": "Unauthorized client"}`).

---

### 4.2 Attestation Router & Apple Crypto Verification (`services/backend/api/endpoints/attest_router.py`)

New backend dependencies in `services/backend` / `packages/backend-core`: `cbor2` (`cryptography` and `PyJWT` are already installed).

#### Endpoints

| Endpoint | Rate Limit | Request | Response |
| :--- | :--- | :--- | :--- |
| `GET /api/attest/challenge` | `30/minute` | — | `{ "challenge": "<32-byte urlsafe base64>" }` (stored in Redis key `attest_nonce:{challenge}`, `TTL=120s`) |
| `POST /api/attest/ios/register` | `10/minute` | `{ "keyId": str, "challenge": str, "attestationObject": "<base64>" }` | `{ "clientToken": "<JWT>", "expiresIn": 1800 }` |
| `POST /api/attest/ios/assert` | `30/minute` | `{ "keyId": str, "challenge": str, "assertion": "<base64>" }` | `{ "clientToken": "<JWT>", "expiresIn": 1800 }` |
| `POST /api/attest/web/turnstile` | `20/minute` | `{ "token": str }` | `200 OK` + `Set-Cookie: kitabim_web_clearance=<24h JWT>` |

#### Apple `attestationObject` Verification Checklist (`/ios/register`)
1. Atomically consume `attest_nonce:{challenge}` from Redis (`GETDEL`); reject `400` if missing/expired.
2. Decode CBOR `attestationObject`: assert `fmt == "apple-appattest"`.
3. Validate `attStmt.x5c` certificate chain (`credCert` → intermediate → pinned **Apple App Attest Root CA**), verifying validity dates and X.509 signatures via centralized algorithm-agile `_verify_asymmetric_signature` (ECDSA and Ed25519 signature verification; credential certificates are restricted to `SUPPORTED_ATTEST_CREDENTIAL_CURVES = (SECP256R1,)`).
4. Compute `nonce = SHA256(authData || SHA256(challenge_bytes))` and verify it matches ASN.1 extension OID `1.2.840.113635.100.8.2` inside `credCert`.
5. Extract uncompressed EC P-256 public key from `credCert` and verify `SHA256(uncompressed_pubkey_bytes) == base64_decode(keyId)`.
6. Parse `authData`:
   - Verify `rpIdHash == SHA256(f"{settings.apple_team_id}.{settings.ios_bundle_id}".encode())`.
   - Verify `signCount == 0`.
   - Verify `aaguid`: in `production`, accept `"appattest\x00\x00\x00\x00\x00\x00\x00"` (and optionally `"appattestdevelop"` only when `settings.ios_allow_sandbox_attest == True` for TestFlight/Xcode device builds).
7. Persist `(key_id, public_key_pem, sign_count=0, environment, app_id)` in `ios_app_attest_keys` and return a 30-minute `client_attest` JWT (`sub=key_id`, `client="ios"`).

#### Apple `assertion` Verification Checklist (`/ios/assert`)
1. Atomically consume `attest_nonce:{challenge}` from Redis (`GETDEL`).
2. Look up `key_id` in `ios_app_attest_keys`; reject `403` if missing or `is_revoked == True`.
3. Decode CBOR `assertion` (`authenticatorData` + `signature`).
4. Verify `rpIdHash == SHA256(f"{settings.apple_team_id}.{settings.ios_bundle_id}".encode())`.
5. Verify `new_sign_count > stored_sign_count` (strict monotonic counter prevents replay).
6. Compute `nonce = SHA256(authenticatorData || SHA256(clientData))` where `clientData = json.dumps({"challenge": challenge}, separators=(",", ":")).encode()`, and verify `signature` over `nonce` using stored `public_key_pem` via `_verify_asymmetric_signature` (`ECDSA` / `Ed25519`).
7. Update `sign_count = new_sign_count`, `last_asserted_at = NOW()`, and return a fresh 30-minute `client_attest` JWT signed with symmetric HMAC (`HS384` default; `ALLOWED_HMAC_JWT_ALGORITHMS = ("HS256", "HS384", "HS512")` supported during zero-downtime key/algorithm rotation).

---

### 4.3 Database Schema (`packages/backend-core/migrations/111_add_ios_app_attest_keys.sql`)

```sql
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
```

---

### 4.4 Web Frontend Changes (`apps/frontend`)

1. **Replace `X-Kitabim-App-Id` with `X-Kitabim-Client: web`:**
   - In [`apps/frontend/src/services/authService.ts`](../../../apps/frontend/src/services/authService.ts), remove `VITE_SECURITY_APP_ID` and send `'X-Kitabim-Client': 'web'` in `getAuthHeaders()`, `authFetch()`, and `refreshAccessToken()`.
   - Remove `ARG VITE_SECURITY_APP_ID` / `ENV VITE_SECURITY_APP_ID` from [`apps/frontend/Dockerfile`](../../../apps/frontend/Dockerfile).
2. **Route remaining bare `fetch()` through `authFetch()`:**
   - Update [`apps/frontend/src/components/graph/GraphView.tsx`](../../../apps/frontend/src/components/graph/GraphView.tsx) (line 200: `/api/books/graph`) to call `authFetch(...)` instead of raw `fetch(...)` so it attaches `X-Kitabim-Client: web` and cookies once `GET` gating is enabled.
3. **Silent Cloudflare Turnstile Clearance:**
   - Extend `GET /api/config` in [`services/backend/main.py`](../../../services/backend/main.py) to return `turnstileEnabled: bool` and `turnstileSiteKey: str`.
   - Update Content-Security-Policy in [`services/backend/main.py`](../../../services/backend/main.py) and [`deploy/gcp/nginx/conf.d/kitabim.conf`](../../../deploy/gcp/nginx/conf.d/kitabim.conf) to allow `https://challenges.cloudflare.com` in `script-src` and `frame-src` when Turnstile is enabled.
   - In `initAppConfig()`, if `turnstileEnabled` is `true` and the session has not yet cleared, render an invisible Turnstile container and exchange the token at `POST /api/attest/web/turnstile` (which sets the 24h `HttpOnly` `kitabim_web_clearance` cookie).
4. **Update CORS Allowed Headers:**
   - In [`services/backend/main.py`](../../../services/backend/main.py), add `"X-Kitabim-Client"` and `"X-Kitabim-Client-Token"` to `CORSMiddleware.allow_headers` (retaining `"X-Kitabim-App-Id"` temporarily during Phase 1 rollout).

---

### 4.5 Local OCR Client (`clients/kitabim-ocr`), Multi-Worker Auth & Parallel Book Coordination

1. **Multi-Process & Multi-Machine Authentication:**
   - **Interactive / OAuth mode (already parallel-safe):** Multiple processes on the same computer share `~/.config/kitabim-ocr-client/token.json` safely via atomic `.token.json.<pid>.<tid>.tmp` renames in [`auth.py`](../../../clients/kitabim-ocr/kitabim_client/auth.py) and non-rotating refresh tokens in [`token_service.py`](../../../packages/backend-core/app/services/token_service.py); separate computers each hold their own `jti` row in `refresh_tokens`.
   - **Headless / Unattended Named CLI Keys (`X-Kitabim-CLI-Key`):** Configure `CLI_API_KEYS="mac-backfill:<secretA>,mac-para-heal:<secretB>,gpu-box-2:<secretC>"`. Update `get_current_user_optional` in [`services/backend/auth/dependencies.py`](../../../services/backend/auth/dependencies.py) (not just `verify_client`) to resolve a matching key into `User(id=f"cli:{worker_name}", email=f"{worker_name}@cli.kitabim.local", display_name=worker_name, role=UserRole.ADMIN, is_active=True)`. This satisfies `Depends(require_admin)` / `Depends(require_editor)`, avoids 7-day OAuth refresh expiry on long batch runs, allows revoking a single machine independently, and stamps `pages.updated_by` with the exact worker identity.
2. **Lock down `GET /api/dictionary/words-bundle`:**
   - Add `current_user: User = Depends(require_editor)` to `get_words_bundle` in [`services/backend/api/endpoints/dictionary_router.py`](../../../services/backend/api/endpoints/dictionary_router.py).
   - Update `fetch_and_cache_words` in [`clients/kitabim-ocr/engine/dictionary.py`](../../../clients/kitabim-ocr/engine/dictionary.py) to attach the authenticated `Authorization: Bearer <token>` header from `kitabim_client.auth` (or `X-Kitabim-CLI-Key`).
3. **Remove `SECURITY_APP_ID` coupling:**
   - Remove the `SECURITY_APP_ID` rotation blocks from [`deploy/gcp/scripts/deploy.sh`](../../../deploy/gcp/scripts/deploy.sh), [`deploy/local/rebuild-and-restart.sh`](../../../deploy/local/rebuild-and-restart.sh), and [`deploy/local/rebuild-and-restart.ps1`](../../../deploy/local/rebuild-and-restart.ps1).
   - Remove `SECURITY_APP_ID` lookups from [`clients/kitabim-ocr/kitabim_client/api.py`](../../../clients/kitabim-ocr/kitabim_client/api.py) once Phase 2 completes.

#### 4.5.1 Parallel Book Coordination (Redis Lease + Optimistic `ocr_version` Guard)

Because `list_backfill_candidates` in [`books_repository.py`](../../../packages/backend-core/app/db/repositories/books_repository.py) orders deterministically by `upload_date ASC, id ASC` and [`heal.py`](../../../clients/kitabim-ocr/heal.py) selects `remaining[0]`, parallel workers running on the same or different pipelines (`backfill`, optical `heal`, paragraph `heal`) coordinate via Redis with **zero new database tables**:

1. **Atomic Redis Book Lease (`POST /api/books/{book_id}/lease` & `DELETE /api/books/{book_id}/lease`):**
   - Protected by `Depends(require_admin)`.
   - Acquires `ocr_lease:{book_id}` in Redis (`SET ocr_lease:{book_id} '{"worker_id":"...","purpose":"..."}' NX EX <OCR_LEASE_TTL_SECONDS>`, default `1800s`); if already held by the *same* `worker_id`, refreshes TTL (`XX EX`) for long multi-hundred-page Surya backfills; if held by another worker, returns `HTTP 409 Conflict` so the caller immediately moves to the next candidate.
   - `GET /api/books/backfill-candidates` ([`books_router.py`](../../../services/backend/api/endpoints/books_router.py)) checks `ocr_lease:{b.id}` via a single batched Redis `MGET` and omits currently leased books from `candidates`—so Worker 1 and Worker 2 automatically claim `candidates[0]` and `candidates[1]`, and `backfill` + `paragraph-heal` never process the same book concurrently.
   - `POST /api/books/{book_id}/replace-ocr` deletes `ocr_lease:{book_id}` upon successful commit (and rejects with `409` if an active lease belongs to a different `worker_id` unless `forceLeaseOverride=true`).
2. **Optimistic Concurrency Guard (`expectedOcrVersion`) on `POST /api/books/{book_id}/replace-ocr`:**
   - Add optional `expected_ocr_version: Optional[str] = Field(default=None, alias="expectedOcrVersion")` to `ReplaceOcrRequest` in [`schemas.py`](../../../packages/backend-core/app/models/schemas.py).
   - When provided, `replace_book_ocr` in [`books_router.py`](../../../services/backend/api/endpoints/books_router.py) verifies `(book.ocr_version or "") == req.expected_ocr_version` before writing pages or uploading pre-backfill GCS backups, returning `HTTP 409 Conflict` if another worker or editor updated the book while this worker was running.
3. **Same-Machine Local Workdir Hygiene (`clients/kitabim-ocr`):**
   - Identify each local process via `KITABIM_WORKER_ID` (defaulting to `f"{hostname}:{pid}:{purpose}"`), namespace temporary book workdirs by purpose (`heal_{purpose}_{book_id}`), and separate default audit logs per purpose when two local processes share `KITABIM_WORK_DIR`.

---

### 4.6 Companion iOS Authentication Changes (`services/backend/api/endpoints/auth_router.py`)

Because iOS `ASWebAuthenticationSession` does not share `HttpOnly` cookies (`kitabim_refresh_token`) with `URLSession`, and Apple App Store Guideline 4.8 requires **Sign in with Apple** alongside third-party OAuth:

1. **Add Native Mobile Token Exchange Endpoints:**
   - `POST /api/auth/google/token`: Verifies Google native iOS SDK `id_token` against Google's JWKS (`settings.oidc_algorithms`, configurable via `OIDC_ALLOWED_ALGORITHMS`, default `"RS256,ES256"`) and `IOS_GOOGLE_CLIENT_ID`, runs existing `evaluate_signup_email_domain` checks for new users, stores refresh token in DB, and returns `{ "access_token": "...", "refresh_token": "...", "token_type": "bearer" }` JSON for iOS Keychain storage.
   - `POST /api/auth/apple/token`: Verifies Apple `identityToken` JWT against `https://appleid.apple.com/auth/keys` (`aud == settings.ios_bundle_id`, `algorithms=list(settings.oidc_algorithms)`), links or creates the user (handling Apple private-relay `@privaterelay.appleid.com` verified emails), and returns `{ "access_token": "...", "refresh_token": "...", "token_type": "bearer" }`.
2. **Support Refresh Token Revocation on Mobile Logout:**
   - Update `POST /api/auth/logout` in [`auth_router.py`](../../../services/backend/api/endpoints/auth_router.py) to accept an optional JSON body `RefreshTokenRequest` (just like `POST /api/auth/refresh` already does on line 441) in addition to the `kitabim_refresh_token` cookie, so iOS and `kitabim-ocr` can cleanly revoke refresh tokens on sign-out.

---

## 5. Configuration & Environment Variables

### `.env` / `Settings` (`packages/backend-core/app/core/config.py`)

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `APPLE_TEAM_ID` | `""` | 10-character Apple Developer Team ID used in `rpIdHash` verification |
| `IOS_BUNDLE_ID` | `"ai.kitabim.app"` | iOS Bundle Identifier (`<APPLE_TEAM_ID>.<IOS_BUNDLE_ID>`) |
| `IOS_ALLOW_SANDBOX_ATTEST` | `"false"` | Allow `appattestdevelop` AAGUID for Xcode / TestFlight builds when `"true"` |
| `IOS_ATTEST_DEBUG_TOKEN` | `""` | Ignored when `ENVIRONMENT=production`; allows Xcode Simulator requests in local/staging |
| `CLIENT_ATTEST_TOKEN_EXPIRE_MINUTES` | `"30"` | Lifetime of minted `X-Kitabim-Client-Token` JWTs |
| `CLI_API_KEYS` | `""` | Comma-separated named `worker_name:secret` pairs (`X-Kitabim-CLI-Key`) resolved to `cli:<worker_name>` Admin identity |
| `OCR_LEASE_TTL_SECONDS` | `"1800"` | Redis TTL (seconds) for per-book `ocr_lease:{book_id}` claims across parallel CLI workers |
| `TURNSTILE_SITE_KEY` | `""` | Public Cloudflare Turnstile widget site key served via `/api/config` |
| `TURNSTILE_SECRET_KEY` | `""` | Server-side Cloudflare Turnstile secret for `/siteverify` |
| `JWT_ALGORITHM` | `"HS384"` | Symmetric HMAC signing algorithm (`HS256` / `HS384` / `HS512` rotation agility via `ALLOWED_HMAC_JWT_ALGORITHMS`) for `access`, `refresh`, `download`, `client_attest`, and `web_clearance` JWTs |
| `JWT_ALLOWED_ALGORITHMS` | `"HS256,HS384,HS512"` | Subset of `ALLOWED_HMAC_JWT_ALGORITHMS` accepted during JWT verification (tighten to `"HS384"` after legacy token expiry) |
| `OIDC_ALLOWED_ALGORITHMS` | `"RS256,ES256"` | Configurable asymmetric JWS algorithm allowlist (`settings.oidc_algorithms`, validated against `ALLOWED_OIDC_ALGORITHMS` at startup) for Google and Apple native mobile OIDC JWKS verification (`mobile_id_tokens.py`) |

> [!NOTE]
> **Post-Quantum & Cryptographic Agility Addendum (2026-12):** All internal HMAC JWTs (`access`, `refresh`, `download`, `client_attest`, `web_clearance`, and `oauth_state`) default to `HS384` (512-bit SHA-384, >=256-bit Grover secret entropy enforced at startup, >=64 chars if hex-encoded) and accept `JWT_ALLOWED_ALGORITHMS` (a validated subset of `ALLOWED_HMAC_JWT_ALGORITHMS = ("HS256", "HS384", "HS512")`) during `kid` rotation. Apple `DCAppAttestService` X.509 and assertion signature checks in `services/backend/auth/app_attest.py` route through `_verify_asymmetric_signature` (ECDSA / Ed25519 dispatch) while restricting credential certificates to `SUPPORTED_ATTEST_CREDENTIAL_CURVES = (ec.SECP256R1,)`, and external OIDC verification in `mobile_id_tokens.py` validates `settings.oidc_algorithms` against `ALLOWED_OIDC_ALGORITHMS` rather than hardcoding `RS256`.

### Runtime `system_configs` Keys (Seeded in `packages/backend-core/app/db/seeds.py`)

| Key | Initial Value | Purpose |
| :--- | :--- | :--- |
| `security_turnstile_enabled` | `"false"` | Enables Cloudflare Turnstile `kitabim_web_clearance` requirement on Web channel; instant kill-switch |
| `security_enforce_get_attestation` | `"false"` | When `"true"`, enforces `verify_client` on non-exempt `/api/*` `GET` requests as well as mutations |

---

## 6. Zero-Downtime Phased Rollout Plan

1. **Phase 1 — Backend Dual-Accept, Parallel CLI Coordination & iOS Unblock (Zero Breaking Changes):**
   - Add migration `111_add_ios_app_attest_keys.sql`, `/api/attest/*` endpoints, native `/api/auth/{google,apple}/token` endpoints, and `verify_client` middleware accepting **both** legacy `X-Kitabim-App-Id` **and** the 3 new channels (with `security_enforce_get_attestation=false`).
   - Add named `CLI_API_KEYS` resolution in `dependencies.py`, Redis book leases (`POST/DELETE /api/books/{id}/lease` + `MGET` filter in `GET /api/books/backfill-candidates`), and optional `expectedOcrVersion` `409` check on `POST /api/books/{id}/replace-ocr`.
   - Lock `GET /api/dictionary/words-bundle` behind `require_editor` and update `clients/kitabim-ocr` (`dictionary.py`, `backfill.py`, `heal.py`) to acquire/release book leases and send `expectedOcrVersion`.
   - iOS teammate can immediately integrate `DeviceCheck` (`DCAppAttestService` + Simulator debug token) and native Sign-In.
2. **Phase 2 — Web Migration & Deploy Script Cleanup:**
   - Update `apps/frontend` (`X-Kitabim-Client: web`, `GraphView.tsx` `authFetch`, optional Turnstile widget) and remove `SECURITY_APP_ID` rotation from `deploy.sh` and `rebuild-and-restart.sh`.
   - Remove legacy `X-Kitabim-App-Id` fallback from `verify_client` after one production deploy.
3. **Phase 3 — Enable Full Public `GET` Protection:**
   - Enable `security_turnstile_enabled=true` in Admin System Configs and verify zero Web errors in logs.
   - Flip `security_enforce_get_attestation=true` so public `/api/*` `GET` JSON endpoints require an attested iOS client, cleared Web browser, or authenticated staff CLI.
