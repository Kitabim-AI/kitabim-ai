# AGENTS.md — Kitabim.AI

## Scope
This file provides guidance for automated agents working in this repo.

## Repository Rules
- Keep the monorepo structure intact.
- Local development uses **Docker Compose**.
- Database: **PostgreSQL** (standalone on the host in local dev; Cloud SQL in production — see Production Deployment below). MongoDB is removed.

## Microservices
- **Backend API**: `services/backend/` — FastAPI HTTP service (uses `packages/backend-core`)
- **Worker**: `services/worker/` — ARQ background job processor (uses `packages/backend-core`)
- **Frontend**: `apps/frontend/` — React/Vite TypeScript SPA
- **Shared backend library**: `packages/backend-core/` — DB models, repos, services, RAG, utils
- **Shared TS types**: `packages/shared/` — TypeScript API contracts shared with frontend

## Standalone Tools (not deployed)
- **Kitabim OCR client**: `clients/kitabim-ocr/` — standalone, non-containerized local desktop tool. Runs OCR (currently Surya OCR) on the user's own hardware and pushes results to Kitabim over its public API. It is not part of Docker Compose, `deploy/local/`, or `deploy/gcp/` — do not add it to rebuild/deploy scripts.

## Technology Stack
- **Frontend**: React 19, TypeScript, Vite, Tailwind CSS
- **Backend API**: Python, FastAPI, SQLAlchemy
- **Worker**: Python, ARQ (async task queue over Redis)
- **Database**: PostgreSQL
- **Cache / Queue**: Redis
- **Storage**: Google Cloud Storage + local `./data/` volume
- **AI/ML**: Google Gemini API, Google ADK, vector embeddings
- **Auth & Security**: `HS384` HMAC JWTs (`HS256`/`HS384`/`HS512` rotation agility) + OAuth2 (Google, Facebook, Twitter/X) + Native iOS OIDC (Apple, Google) + Multi-Client Attestation (Apple App Attest, Google Play Integrity, Cloudflare Turnstile, `X-Kitabim-CLI-Key`) + Post-Quantum TLS 1.3 (`X25519MLKEM768` on OpenSSL 3.5+)

## Key Domains
1. **OCR Pipeline**: PDF → OCR → Chunking → Embedding → Word Index
2. **RAG System**: Cross-lingual Query (`ug` / `en`) → Retrieval → Gemini generation (answer language follows active UI language)
3. **Multilingual & Multi-Script UI (`ug` RTL / `uly` / `cyr` / `en` LTR)**: Uyghur (UEY) is default at `/`; ULY lives at `/uly/` (`ug-Latn`, **`Zërekchaq`**); Uyghur Cyrillic lives at `/cyr/` (`ug-Cyrl`, **`Зерәкчақ`**); English lives at `/en/` (`en`, **`Zérekchaq`**). All share one origin & cookies (`apps/frontend/src/i18n/localePath.ts`). Script display/input conversion routes through `apps/frontend/src/utils/uyghurScript.ts`; book metadata uses `apps/frontend/src/utils/bookLocalization.ts` (`title_en`, `author_en`, fallback to Uyghur).
4. **Spell-Check**: Uyghur spell-checking with custom auto-correct rules and dictionary
5. **User Management**: JWT auth, OAuth providers, usage/rate limiting
6. **Admin Panel**: System config, dictionary editor, auto-correct rules, user management, stats, per-language featured questions (`All | UG | EN`)

## Shared Configuration
- Environment variables live at the repo root in `.env` (see `.env.template`).
- Shared data volume is `./data/` (uploads and page images).
- GCP deployment env lives in `deploy/gcp/.env` (see `deploy/gcp/.env.template`).

## Local Dev (Docker Compose)
- Build images and start all services: `./deploy/local/rebuild-and-restart.sh all`
- Rebuild a single service: `./deploy/local/rebuild-and-restart.sh [frontend|backend|worker]`
- PostgreSQL runs as a **standalone service on the host machine** — not a Docker container. Containers connect via `host.docker.internal:5432`; connect from the host at `localhost:5432`.
- Frontend: http://localhost:30080 | Backend: http://localhost:30800
- **CRITICAL LOCAL RULE**: Do not rely on local dev servers (like `npm run dev`) for final change application. You MUST always use Docker Compose to ensure changes are reflected.

## Production Deployment & Data Safety
- **CRITICAL PRODUCTION RULE**: Use the automated deployment script for all production releases. This ensures the correct architecture (linux/amd64), registry tagging, and VM sync.
- Run: `./deploy/gcp/scripts/deploy.sh [IMAGE_TAG]` from the repository root.
- The script handles building, pushing, and remote deployment commands.
- GCP infra: Compute Engine VM (`kitabim-prod`, `us-south1-c`) + Cloud Storage (`us-south1`) + Nginx reverse proxy (`nginx:1.28-alpine`, OpenSSL 3.5+ with hybrid `X25519MLKEM768` post-quantum TLS 1.3 in `deploy/gcp/nginx/`) + **Cloud SQL for PostgreSQL 17** (`ENCRYPTED_ONLY` external managed instance reached over private IP `10.158.0.5` with `DB_SSL_MODE=verify-ca` and `/etc/cloudsql/server-ca.pem`).
- **GCP Zero-Trust & PQC Posture**:
  - `Dockerfile.backend` and `Dockerfile.worker` pin `python:3.13-slim-trixie` (enforcing OpenSSL >= 3.5 at build time for outbound `X25519MLKEM768` TLS 1.3).
  - Production `backend` and `worker` authenticate to GCS keylessly via the GCE VM's attached IAM Service Account (`ai-kitabim-prod-sa`, GCE Metadata Server) — never re-add static `/etc/gcs/key.json` mounts to `deploy/gcp/docker-compose.yml`.
  - Production SSH port `22` (`allow-ssh-internal`) is restricted strictly to Google Identity-Aware Proxy (`35.235.240.0/20`); all `gcloud compute ssh` / `scp` calls to `kitabim-prod` MUST pass `--tunnel-through-iap`.
- **DATA SAFETY RULES**:
  1. Never run `docker system prune --volumes` or any prune flag that deletes persistent storage volumes in production or local environments.
  2. Never stop or remove stateful database containers (`neo4j`, `redis`) during routine application code deployments. PostgreSQL is Cloud SQL in production, not a container, so it has no container lifecycle to protect — the equivalent risk there is an accidental Cloud SQL instance stop/delete.
  3. Never execute destructive graph data reset operations (`scripts/reset_graph_data.py`) without explicit user permission (`--confirm-reset-all-graph-data`).

## File Management & Tooling
- **SCRIPTS**: Operational, diagnostic, and testing scripts MUST be placed in `scripts/`. Local deployment/rebuild scripts MUST be in `deploy/local/`. Never create ad-hoc scripts in the root or service folders.
- **DOCUMENTATION**: All documentation (other than root-level `README.md` and `AGENTS.md`) MUST be placed in `docs/<branch-name>/` (e.g. `docs/main/` on the `main` branch), unless explicitly asked otherwise. Run `git branch --show-current` to get the current branch name.
- **CLEANUP**: Always clean up temporary files, scratchpads, or logs immediately after use. Do not leave `.txt` or `.json` artifacts in the root.

## Code Conventions
- Shared business logic lives in `packages/backend-core/app/` — not in service folders.
- Backend-specific code (routes, auth, locales) lives in `services/backend/`.
- Worker-specific code (jobs, scanners) lives in `services/worker/`.
- Keep secrets out of the frontend; all AI calls are proxied via the backend.
- Prefer small, surgical edits; update docs when behavior changes.
- **LLM Prompts Language Rule**: ALL LLM system prompts in code MUST be written in English. NEVER write LLM system prompts in Uyghur in the codebase. Explicitly specify input language and output language/script requirements in English within the prompt (e.g. *"Input book pages are in Uyghur. All output text fields must be strictly written in modern Uyghur using Uyghur Arabic script"*, or target English output when serving `response_lang="en"` / `summary_en`).
- **Multilingual UI / Regression Rule**: Never alter Uyghur (`ug` / `rtl`) text or layout when editing LTR UI (`en` / `uly` / `cyr`). Use logical CSS properties (`ps-*`, `pe-*`, `ms-*`, `me-*`, `start-*`, `end-*`, `text-start`), `uyghurScript.ts` (`isConvertedUyghurScript` / `convertUyghurForDisplay` / `inputToUey`), and `getBookDisplayTitle` / `getBookDisplayAuthor` from `apps/frontend/src/utils/bookLocalization.ts`. Assistant names: **`Zérekchaq`** (`en`), **`Zërekchaq`** (`uly`), **`Зерәкчақ`** (`cyr`).
