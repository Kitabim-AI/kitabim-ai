# Database Layer (`app/db`)

## Overview
Defines the SQLAlchemy 2.0 ORM domain models, database engine initialization, connection pooling, async session management, initial configuration seeding, and entity repositories.

## Interface
- `[models.py:Base]` — Declarative ORM base class for all database models.
- `[models.py:Book]` — ORM model for books, pipeline milestone tracking, and OCR backfill provenance.
- `[models.py:Page]` — ORM model for book pages, OCR text, printed/detected page numbers, and processing statuses.
- `[models.py:BookSection]` — ORM model for two-tier book structure sections (`chapter` -> `work`) and block/page spans.
- `[models.py:Chunk]` — ORM model for document chunks, cross-page spans, section links, text hashes, and vector embeddings (`pgvector`).
- `[models.py:ChunkBM25]` — Sidecar ORM model storing morphology-aware lemmatized Uyghur BM25 text indexed by PostgreSQL `pg_textsearch`.
- `[models.py:User]` / `[models.py:RefreshToken]` — ORM models for user identity and token sessions.
- `[models.py:IosAppAttestKey]` — ORM model storing verified Apple `DCAppAttestService` device public keys, environments, and monotonic assertion counters.
- `[models.py:TtsAudioCache]` / `[models.py:UserTtsUsage]` — ORM models for cached Q&A TTS MP3 metadata/costs and daily uncached TTS synthesis quotas.
- `[models.py:SystemConfig]` — ORM model for dynamic configuration parameters.
- `[models.py:RAGEvaluation]` — ORM model for RAG response quality metrics and token costs.
- `[models.py:BatchOCRJob]` — Batch processing job models (`BatchOCRJob`, `BatchEmbeddingJob`, `BatchSummaryJob`).
- `[models.py:HistoryDictionary]` — Lexicon & reference models (`Word`, `Dictionary`, `Synonym`, `Proverb`, `Quran`, `HistoryDictionary`, `NamesDictionary`, `EnglishUyghurDictionary`, `UyghurEnglishDictionary`).
- `[models.py:Conversation]` — Models for user chat histories, reading state, and entity resolution (`Conversation`, `ConversationMessage`, `ReadingProgress`, `Bookmark`, `GraphResolutionQueue`, `GraphResolutionReview`, `GraphMergeLog`).
- `[session.py:build_db_ssl_context]` — Builds an explicit `ssl.SSLContext` (`disable` | `require` | `verify-ca` | `verify-full`) for `asyncpg` Direct TLS connections, clearing `ssl.VERIFY_X509_STRICT` on Python 3.13+ for Google Cloud SQL `GOOGLE_MANAGED_INTERNAL_CA` compatibility.
- `[session.py:init_db]` — Initializes the SQLAlchemy async engine and session factory.
- `[session.py:close_db]` — Closes the async engine and releases connection pool resources.
- `[session.py:get_session]` — Async generator yielding scoped `AsyncSession` instances.
- `[session.py:get_engine]` — Returns the active `AsyncEngine` instance.
- `[seeds.py:seed_system_configs]` — Idempotently seeds default system configurations into PostgreSQL (including OCR, RAG, embedding, spell-check, and `auth_usercheck_enabled` / `auth_blocked_email_domains` signup gate defaults).
- [Repositories](./repositories/README.md) — Subdirectory providing domain repository query classes.

## Invariants
- `[session.py:get_database_url]` — Enforces the `postgresql+asyncpg://` async driver protocol.
- `[seeds.py:seed_system_configs]` — Idempotent execution: seeds default system configuration keys without overwriting existing admin-modified values.
- `[models.py]` — Foreign keys, cascading constraints, and timestamp mixins (`created_at`, `updated_at`) are strictly declared on relational entities.

## Side Effects
- Establishes persistent async connection pools to PostgreSQL via SQLAlchemy and `asyncpg`.
- Commits initial system configuration seeds to the database on system startup.

## Verification
- Run: `pytest packages/backend-core/tests`
