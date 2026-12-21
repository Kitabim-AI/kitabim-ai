# AGENTS.md — Backend API

## Service Purpose
FastAPI REST API service. Handles all HTTP requests from the frontend, authentication, and orchestrates uploads, RAG queries, spell-check, and admin operations. Does NOT run background jobs — those go to the worker via Redis/ARQ.

## Code Location
- **Backend-specific code lives here** (`services/backend/`): `main.py`, `api/`, `auth/`, `locales/`
- **Shared business logic** lives in `packages/backend-core/app/` (DB models, repos, services, RAG, utils, queue)
- Both are on `PYTHONPATH` in the Docker image

## Structure
```
services/backend/
  main.py                             ← FastAPI app entry point & multi-client attestation middleware
  requirements.txt                    ← Python dependencies
  api/
    endpoints/
      ai_router.py                    ← AI/Gemini OCR proxy endpoint
      attest_router.py                ← iOS App Attest & Web Turnstile attestation
      auth_router.py                  ← Authentication (web OAuth, mobile OIDC, refresh, logout)
      auto_correct_rules_router.py    ← Auto-correction rule management
      bookmarks_router.py             ← User reading progress & page bookmarks
      books_router.py                 ← Book catalog CRUD, uploads, backfill leases, showcase & graph
      cache_router.py                 ← Operator/admin Redis cache invalidation
      chat_router.py                  ← Chat/RAG query & conversation endpoints
      contact_router.py               ← Contact form submission & admin inbox
      dictionary_router.py            ← Explanatory Uyghur dictionary & spelling check
      english_uyghur_router.py        ← English-Uyghur dictionary endpoints
      graph_admin_router.py           ← Knowledge graph entity split/unmerge & review queue
      history_dictionary_router.py    ← Historical dictionary CRUD
      names_dictionary_router.py      ← Uyghur proper names dictionary
      proverbs_router.py              ← Uyghur proverbs search & admin CRUD
      questions_router.py             ← Featured Q&A showcase & admin curation
      quran_router.py                 ← Quran surahs, ayahs & search
      share_router.py                 ← OpenGraph social share previews & redirects
      spell_check_router.py           ← Uyghur spell-check review & correction apply
      stats_router.py                 ← System, RAG quality & pipeline telemetry stats
      synonyms_router.py              ← Uyghur synonyms dictionary
      system_configs_router.py        ← Dynamic system config & circuit-breaker admin
      tts_router.py                   ← Gemini Q&A Text-to-Speech streaming & cached MP3 audio
      users_router.py                 ← User role & status management (admin)
      words_router.py                 ← Spell-check base lexicon words CRUD
  auth/
    app_attest.py                     ← Apple DCAppAttestService & Cloudflare Turnstile verifier
    dependencies.py                   ← FastAPI auth & RBAC dependencies (LRU -> Redis -> DB)
    email_domain_guard.py             ← UserCheck pre-signup disposable email domain gate
    jwt_handler.py                    ← Symmetric HMAC (HS384/HS256/HS512) JWT creation & validation
    mobile_id_tokens.py               ← Native Google & Apple OIDC ID-token JWKS verification
    oauth_providers.py                ← OAuth state JWTs, admin promotion & placeholder guards
    providers/
      base_provider.py                ← Base OAuth provider interface
      google_provider.py              ← Google OAuth 2.0
      facebook_provider.py            ← Facebook OAuth 2.0
      twitter_provider.py             ← Twitter/X OAuth 2.0 (PKCE)
      instagram_provider.py           ← Instagram OAuth 2.0
  locales/
    en.json                    ← English i18n strings
    ug.json                    ← Uyghur i18n strings
  tests/
    api/                       ← Endpoint tests
    auth/                      ← Auth unit tests
```

## Run (Dev)
```bash
PYTHONPATH=packages/backend-core:services/backend uvicorn main:app --reload --port 8000 --app-dir services/backend
```

## Dependencies
- PostgreSQL (required)
- Redis (required — used to enqueue jobs for the worker)

## Notes
- Backend owns all AI API keys; never expose them to the frontend.
- Backend-specific code belongs in `services/backend/`. Shared/reusable code belongs in `packages/backend-core/app/`.
- Local dev uses Docker Compose (`./deploy/local/rebuild-and-restart.sh backend`).

## Standard Rules
- **GLOBAL RULES**: Refer to the root `AGENTS.md` for standardized project rules.
- **SCRIPTS**: All operational/debug scripts MUST go in the root `scripts/` folder.
- **DOCS**: All new documentation MUST go in `docs/<branch-name>/` (e.g. `docs/main/`). Run `git branch --show-current` for the branch name.
