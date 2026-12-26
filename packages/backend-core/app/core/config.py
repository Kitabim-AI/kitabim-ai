from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import os
from dotenv import load_dotenv

load_dotenv(override=True)

SERVICE_ROOT = Path(__file__).resolve().parents[2]
try:
    REPO_ROOT = SERVICE_ROOT.parents[1]
except IndexError:
    REPO_ROOT = SERVICE_ROOT


@dataclass(frozen=True)
class Settings:
    project_name: str = "Kitabim.AI"

    # API Keys / Models
    gemini_api_key: str | None = os.getenv("GEMINI_API_KEY")
    # OCR, chat, categorization, and embedding models are ONLY configured
    # via the system_configs table. There are NO env-var or hardcoded fallbacks
    # for model names — if a key is missing from system_configs the call will
    # raise a RuntimeError so the misconfiguration is immediately visible.

    # Database
    database_url: str | None = os.getenv("DATABASE_URL")  # PostgreSQL connection string
    # Direct TLS settings for PostgreSQL / Cloud SQL (disable | require | verify-ca | verify-full)
    db_ssl_mode: str = os.getenv("DB_SSL_MODE", "").strip().lower()
    db_ssl_root_cert: str = os.getenv("DB_SSL_ROOT_CERT", "").strip()
    db_ssl_cert: str = os.getenv("DB_SSL_CERT", "").strip()
    db_ssl_key: str = os.getenv("DB_SSL_KEY", "").strip()
    # Pool configuration (production-optimized)
    # Backend pool: Serves web requests (should have priority)
    # Worker pool: Background processing (limited to reserve connections for backend)
    db_pool_size: int = int(os.getenv("DB_POOL_SIZE", "10"))
    db_max_overflow: int = int(os.getenv("DB_MAX_OVERFLOW", "15"))
    # Worker-specific pool limits (smaller to reserve connections for backend)
    worker_db_pool_size: int = int(os.getenv("WORKER_DB_POOL_SIZE", "5"))
    worker_db_max_overflow: int = int(os.getenv("WORKER_DB_MAX_OVERFLOW", "10"))

    # Storage
    storage_backend: str = os.getenv("STORAGE_BACKEND", "local")
    gcs_data_bucket: str | None = os.getenv("GCS_DATA_BUCKET")
    gcs_media_bucket: str | None = os.getenv("GCS_MEDIA_BUCKET")

    # Directories
    data_dir: Path = Path(os.getenv("DATA_DIR", str(REPO_ROOT / "data")))
    uploads_dir: Path = data_dir / "uploads"
    covers_dir: Path = data_dir / "covers"
    max_cover_upload_bytes: int = int(
        os.getenv("MAX_COVER_UPLOAD_BYTES", str(5 * 1024 * 1024))
    )
    max_book_upload_bytes: int = int(
        os.getenv("MAX_BOOK_UPLOAD_BYTES", str(500 * 1024 * 1024))
    )
    max_cover_image_pixels: int = int(os.getenv("MAX_COVER_IMAGE_PIXELS", "25000000"))

    # Parallel Processing
    max_parallel_spell_check: int = int(os.getenv("MAX_PARALLEL_SPELL_CHECK", "6"))
    max_concurrent_spell_check_books: int = int(
        os.getenv("MAX_CONCURRENT_SPELL_CHECK_BOOKS", "3")
    )
    max_parallel_auto_correct: int = int(os.getenv("MAX_PARALLEL_AUTO_CORRECT", "10"))

    # Batch Sizes
    embed_batch_size: int = int(os.getenv("EMBED_BATCH_SIZE", "50"))

    # OCR Settings
    ocr_max_retries: int = int(os.getenv("OCR_MAX_RETRIES", "4"))
    ocr_page_zoom_factor: float = float(os.getenv("OCR_PAGE_ZOOM_FACTOR", "1.5"))
    # Hard ceiling on a single OCR call's output. Without this, a model that
    # fails to stop cleanly (repetition loop, leaked reasoning) generates --
    # and bills -- until its own internal max, which can run to hundreds of
    # thousands of tokens for one page. 4096 is generous headroom over any
    # real page in this corpus (which top out in the low thousands of chars).
    ocr_max_output_tokens: int = int(os.getenv("OCR_MAX_OUTPUT_TOKENS", "4096"))

    # RAG Settings
    rag_score_threshold: float = float(os.getenv("RAG_SCORE_THRESHOLD", "0.50"))
    rag_top_k: int = int(os.getenv("RAG_TOP_K", "25"))
    rag_max_chars_per_book: int = int(os.getenv("RAG_MAX_CHARS_PER_BOOK", "6000"))

    # Book Summary / Hierarchical RAG Settings
    summary_top_k: int = int(os.getenv("SUMMARY_TOP_K", "5"))
    summary_threshold: float = float(os.getenv("SUMMARY_THRESHOLD", "0.30"))
    summary_max_chars: int = int(os.getenv("SUMMARY_MAX_CHARS", "3000000"))

    # Chunking Settings
    # chunk_size is the SOFT TARGET: multi-paragraph regions close a chunk once
    # they pass this size at a paragraph boundary. Individual paragraphs (with
    # their footnotes) are atomic and never split below the embedding-safety
    # ceiling, so a large paragraph yields one large chunk while multi-paragraph
    # regions yield several smaller ones. chunk_min_size folds away tiny chunks.
    chunk_size: int = int(os.getenv("CHUNK_SIZE", "1500"))
    chunk_overlap: int = int(os.getenv("CHUNK_OVERLAP", "200"))
    chunk_min_size: int = int(os.getenv("CHUNK_MIN_SIZE", "350"))

    # Logging
    log_level: str = os.getenv("LOG_LEVEL", "WARNING")  # DEBUG, INFO, WARNING, ERROR

    # LLM Circuit Breaker
    llm_cb_failure_threshold: int = int(os.getenv("LLM_CB_FAILURE_THRESHOLD", "5"))
    llm_cb_recovery_seconds: int = int(os.getenv("LLM_CB_RECOVERY_SECONDS", "30"))
    llm_cb_half_open_max_calls: int = int(os.getenv("LLM_CB_HALF_OPEN_MAX_CALLS", "1"))
    llm_cb_cooling_period: int = int(
        os.getenv("LLM_CB_COOLING_PERIOD", "60")
    )  # Grace period after service restart (seconds)

    # Gemini API rate limits (RPM)
    gemini_text_rpm: int = int(os.getenv("GEMINI_TEXT_RPM", "10"))
    gemini_ocr_rpm: int = int(os.getenv("GEMINI_OCR_RPM", "30"))
    gemini_embed_rpm: int = int(os.getenv("GEMINI_EMBED_RPM", "100"))
    gemini_tts_rpm: int = int(os.getenv("GEMINI_TTS_RPM", "15"))

    # Queue / Workers
    redis_url: str = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    neo4j_url: str = os.getenv("NEO4J_URL", "bolt://localhost:37687")
    queue_max_jobs: int = int(os.getenv("QUEUE_MAX_JOBS", "2"))
    queue_job_timeout: int = int(os.getenv("QUEUE_JOB_TIMEOUT", "7200"))
    maintenance_retention_days: int = int(os.getenv("MAINTENANCE_RETENTION_DAYS", "7"))

    # Pipeline Feature Flags

    # Database query timeout (seconds) — prevents runaway queries from holding pool connections
    db_query_timeout: int = int(os.getenv("DB_QUERY_TIMEOUT", "120"))

    # Authentication / JWT
    jwt_secret_key: str = os.getenv("JWT_SECRET_KEY", "")
    jwt_algorithm: str = os.getenv("JWT_ALGORITHM", "HS384")
    jwt_allowed_algorithms: str = os.getenv(
        "JWT_ALLOWED_ALGORITHMS", "HS256,HS384,HS512"
    )
    jwt_access_token_expire_minutes: int = int(
        os.getenv("JWT_ACCESS_TOKEN_EXPIRE_MINUTES", "60")
    )
    jwt_refresh_token_expire_days: int = int(
        os.getenv("JWT_REFRESH_TOKEN_EXPIRE_DAYS", "7")
    )
    jwt_active_kid: str = os.getenv("JWT_ACTIVE_KID", "v1")
    jwt_rotation_secrets: str = os.getenv("JWT_ROTATION_SECRETS", "")
    oidc_allowed_algorithms: str = os.getenv("OIDC_ALLOWED_ALGORITHMS", "RS256,ES256")

    # Google OAuth
    google_client_id: str = os.getenv("GOOGLE_CLIENT_ID", "")
    ios_google_client_id: str = os.getenv("IOS_GOOGLE_CLIENT_ID", "")
    google_client_secret: str = os.getenv("GOOGLE_CLIENT_SECRET", "")
    google_redirect_uri: str = os.getenv(
        "GOOGLE_REDIRECT_URI", "http://localhost:8000/api/auth/google/callback"
    )

    # Facebook OAuth
    facebook_client_id: str = os.getenv("FACEBOOK_CLIENT_ID", "")
    facebook_client_secret: str = os.getenv("FACEBOOK_CLIENT_SECRET", "")
    facebook_redirect_uri: str = os.getenv(
        "FACEBOOK_REDIRECT_URI", "http://localhost:8000/api/auth/facebook/callback"
    )

    # Twitter OAuth
    twitter_client_id: str = os.getenv("TWITTER_CLIENT_ID", "")
    twitter_client_secret: str = os.getenv("TWITTER_CLIENT_SECRET", "")
    twitter_redirect_uri: str = os.getenv(
        "TWITTER_REDIRECT_URI", "http://localhost:8000/api/auth/twitter/callback"
    )

    # Instagram OAuth
    instagram_client_id: str = os.getenv("INSTAGRAM_CLIENT_ID", "")
    instagram_client_secret: str = os.getenv("INSTAGRAM_CLIENT_SECRET", "")
    instagram_redirect_uri: str = os.getenv(
        "INSTAGRAM_REDIRECT_URI", "http://localhost:8000/api/auth/instagram/callback"
    )

    # Auth Behavior
    default_user_role: str = os.getenv("DEFAULT_USER_ROLE", "reader")
    admin_emails: str = os.getenv(
        "ADMIN_EMAILS", ""
    )  # Comma-separated list of admin emails
    usercheck_enabled: bool = os.getenv(
        "USERCHECK_ENABLED", "false"
    ).strip().lower() in ("true", "1", "yes")
    usercheck_api_key: str = os.getenv("USERCHECK_API_KEY", "")

    # Cookie Security (set ALLOW_INSECURE_COOKIES=true for local HTTP dev)
    cookie_secure: bool = os.getenv("ALLOW_INSECURE_COOKIES", "false").lower() != "true"

    # CORS Settings - Allowed origins for API access
    cors_origins: str = os.getenv(
        "CORS_ORIGINS",
        "https://kitabim.ai,https://www.kitabim.ai,http://localhost:3000,http://localhost:30080",
    )

    # Base URL of the frontend app (used for generating share/deep-link URLs)
    frontend_base_url: str = os.getenv("FRONTEND_BASE_URL", "https://kitabim.ai")

    # Environment (development, staging, production)
    environment: str = os.getenv("ENVIRONMENT", "development")

    # IP hashing salt (for privacy-compliant IP storage)
    ip_salt: str = os.getenv("IP_SALT", "")

    # Redis Cache
    redis_cache_enabled: bool = (
        os.getenv("REDIS_CACHE_ENABLED", "true").lower() == "true"
    )
    redis_cache_default_ttl: int = int(os.getenv("REDIS_CACHE_DEFAULT_TTL", "300"))
    redis_cache_key_prefix: str = os.getenv("REDIS_CACHE_KEY_PREFIX", "kitabim:cache:")

    # Per-feature TTLs (seconds)
    cache_ttl_books: int = int(os.getenv("CACHE_TTL_BOOKS", "900"))
    cache_ttl_system_config: int = int(os.getenv("CACHE_TTL_SYSTEM_CONFIG", "600"))
    cache_ttl_categories: int = int(os.getenv("CACHE_TTL_CATEGORIES", "900"))
    cache_ttl_rag_query: int = int(os.getenv("CACHE_TTL_RAG_QUERY", "3600"))
    # How long a word's "share of books mentioning it" is cached for the
    # one-word title filter in find_books_by_title.
    cache_ttl_title_word_share: int = int(
        os.getenv("CACHE_TTL_TITLE_WORD_SHARE", "86400")
    )
    cache_ttl_user_profile: int = int(os.getenv("CACHE_TTL_USER_PROFILE", "300"))
    cache_ttl_stats: int = int(os.getenv("CACHE_TTL_STATS", "120"))
    cache_ttl_summary_search: int = int(os.getenv("CACHE_TTL_SUMMARY_SEARCH", "1800"))
    cache_ttl_proverbs: int = int(
        os.getenv("CACHE_TTL_PROVERBS", "86400")
    )  # 1 day by default
    cache_ttl_ocr_frequent_corrections: int = int(
        os.getenv("CACHE_TTL_OCR_FREQUENT_CORRECTIONS", "86400")
    )  # 1 day by default; explicitly invalidated on auto_correct_rules writes

    # Cache behavior
    cache_skip_for_admins: bool = (
        os.getenv("CACHE_SKIP_FOR_ADMINS", "true").lower() == "true"
    )
    cache_max_keys_per_pattern: int = int(
        os.getenv("CACHE_MAX_KEYS_PER_PATTERN", "1000")
    )

    # Security - Blocked paths/prefixes for crawler noise reduction
    # These are common attack/scan paths that are not used by the application
    security_block_paths: str = os.getenv("SECURITY_BLOCK_PATHS", "")
    security_block_prefixes: str = os.getenv(
        "SECURITY_BLOCK_PREFIXES",
        "/api/v1/,/api/v2/,/api/uploads/,/api/media/,/api/files/,/api/storage/,/api/blob/,/api/import/,"
        "/api/assets/,/api/products/,/api/catalog/,/api/gallery/,/api/drive/,/api/s3/,/api/batch/,"
        "/api/bulk/,/api/multipart/,/api/upwload,/api/profile/,/api/account/,/api/users/avatar",
    )
    security_app_id: str = os.getenv("SECURITY_APP_ID", "")
    operator_token: str = os.getenv("OPERATOR_TOKEN", "")

    # Multi-Client Attestation & CLI Worker Auth
    android_package_name: str = os.getenv("ANDROID_PACKAGE_NAME", "").strip()
    android_allow_dev_attest: bool = os.getenv(
        "ANDROID_ALLOW_DEV_ATTEST", "false"
    ).strip().lower() in ("true", "1", "yes")
    apple_team_id: str = os.getenv("APPLE_TEAM_ID", "").strip()
    ios_bundle_id: str = os.getenv("IOS_BUNDLE_ID", "ai.kitabim.app").strip()
    ios_allow_sandbox_attest: bool = os.getenv(
        "IOS_ALLOW_SANDBOX_ATTEST", "false"
    ).strip().lower() in ("true", "1", "yes")
    ios_attest_debug_token: str = os.getenv("IOS_ATTEST_DEBUG_TOKEN", "").strip()
    client_attest_token_expire_minutes: int = int(
        os.getenv("CLIENT_ATTEST_TOKEN_EXPIRE_MINUTES", "30")
    )
    cli_api_keys: str = os.getenv("CLI_API_KEYS", "")
    ocr_lease_ttl_seconds: int = int(os.getenv("OCR_LEASE_TTL_SECONDS", "1800"))
    turnstile_site_key: str = os.getenv("TURNSTILE_SITE_KEY", "").strip()
    turnstile_secret_key: str = os.getenv("TURNSTILE_SECRET_KEY", "").strip()

    trusted_proxy_hosts: str = os.getenv(
        "TRUSTED_PROXY_HOSTS",
        "127.0.0.1,::1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16",
    )

    # Providers
    embedding_provider: str = os.getenv("EMBEDDING_PROVIDER", "gemini")
    llm_provider: str = os.getenv("LLM_PROVIDER", "gemini")
    vector_store_provider: str = os.getenv("VECTOR_STORE_PROVIDER", "pgvector")

    def __post_init__(self) -> None:
        # Compute jwt_secrets dict once on startup
        secrets_map = {}
        rotation_secrets = self.jwt_rotation_secrets
        if rotation_secrets:
            for pair in rotation_secrets.split(","):
                if ":" in pair:
                    kid, secret = pair.split(":", 1)
                    secrets_map[kid.strip()] = secret.strip()

        if self.jwt_active_kid not in secrets_map and self.jwt_secret_key:
            secrets_map[self.jwt_active_kid] = self.jwt_secret_key

        object.__setattr__(self, "_jwt_secrets_cache", secrets_map)

        # Parse named CLI worker keys ("worker_a:secret1,worker_b:secret2" or bare "secret")
        cli_pairs: list[tuple[str, str]] = []
        if self.cli_api_keys:
            for idx, entry in enumerate(self.cli_api_keys.split(","), start=1):
                raw = entry.strip()
                if not raw:
                    continue
                if ":" in raw:
                    w_name, w_secret = raw.split(":", 1)
                    w_name = w_name.strip()
                    w_secret = w_secret.strip()
                else:
                    w_name = f"worker-{idx}"
                    w_secret = raw
                if w_name and w_secret:
                    cli_pairs.append((w_name, w_secret))
        object.__setattr__(self, "_cli_api_key_pairs", tuple(cli_pairs))

        jwt_algs = tuple(
            alg.strip()
            for alg in (self.jwt_allowed_algorithms or "").split(",")
            if alg.strip()
        ) or (self.jwt_algorithm,)
        object.__setattr__(self, "_jwt_algorithms", jwt_algs)

        oidc_algs = tuple(
            alg.strip()
            for alg in (self.oidc_allowed_algorithms or "").split(",")
            if alg.strip()
        ) or ("RS256",)
        object.__setattr__(self, "_oidc_algorithms", oidc_algs)

    @property
    def jwt_secrets(self) -> dict[str, str]:
        return self._jwt_secrets_cache

    @property
    def cli_api_key_pairs(self) -> tuple[tuple[str, str], ...]:
        return self._cli_api_key_pairs

    @property
    def allowed_jwt_algorithms(self) -> tuple[str, ...]:
        return self._jwt_algorithms

    @property
    def oidc_algorithms(self) -> tuple[str, ...]:
        return self._oidc_algorithms


settings = Settings()

# Ensure directories exist
settings.uploads_dir.mkdir(parents=True, exist_ok=True)
settings.covers_dir.mkdir(parents=True, exist_ok=True)
