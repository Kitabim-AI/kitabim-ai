from __future__ import annotations

from contextlib import asynccontextmanager
import logging
import secrets
import time
import uuid
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy.ext.asyncio import AsyncSession
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded

from api.endpoints import (
    ai_router,
    attest_router,
    auth_router,
    bookmarks_router,
    books_router,
    chat_router,
    users_router,
    system_configs_router,
    stats_router,
    contact_router,
    spell_check_router,
    auto_correct_rules_router,
    dictionary_router,
    words_router,
    synonyms_router,
    history_dictionary_router,
    names_dictionary_router,
    english_uyghur_router,
    share_router,
    cache_router,
    questions_router,
    proverbs_router,
    quran_router,
    graph_admin_router,
    tts_router,
)
from app.core.config import settings
from app.db.session import (
    init_db,
    close_db,
    get_session,
)  # SQLAlchemy session management
from app.core.i18n import I18n, set_current_lang, t

from app.utils.observability import configure_logging, log_json, request_id_var
from auth.email_domain_guard import probe_usercheck_status, validate_usercheck_config
from auth.dependencies import is_staff_or_cli_request, match_cli_api_key
from auth.jwt_handler import (
    TokenExpiredError,
    TokenInvalidError,
    decode_jwt,
    validate_jwt_secret,
)
from auth.mobile_id_tokens import validate_oidc_algorithms

from app.services.storage_service import storage
from fastapi.responses import RedirectResponse, FileResponse, JSONResponse

import os as _os

# Locales live next to main.py in services/backend/, not in packages/backend-core
I18n._locales_dir = _os.path.join(_os.path.dirname(__file__), "locales")


async def redis_pubsub_listener():
    """Background task to listen to Redis Pub/Sub invalidation channel."""
    import asyncio
    from app.services.cache_service import cache_service
    from auth.dependencies import user_lru_cache

    logger = logging.getLogger("app.pubsub")
    logger.info("Starting Redis Pub/Sub user invalidation listener...")

    while True:
        try:
            client = await cache_service.get_client()
            if not client:
                await asyncio.sleep(5)
                continue

            pubsub = client.pubsub()
            await pubsub.subscribe("user_invalidation")

            async for message in pubsub.listen():
                if message and message.get("type") == "message":
                    try:
                        data = message["data"]
                        user_id = (
                            data.decode("utf-8")
                            if isinstance(data, bytes)
                            else str(data)
                        )
                        logger.info(
                            f"Received user invalidation event for user_id: {user_id}"
                        )
                        if user_id == "__ALL__":
                            user_lru_cache.clear()
                            logger.info("Cleared entire local user LRU cache")
                        else:
                            evicted = user_lru_cache.delete(user_id)
                            logger.info(
                                f"Evicted user_id {user_id} from local user LRU cache: {evicted}"
                            )
                    except Exception as ex:
                        logger.error(f"Error processing pubsub message: {ex}")
        except asyncio.CancelledError:
            logger.info("Redis Pub/Sub listener task cancelled.")
            break
        except Exception as e:
            logger.error(f"Redis Pub/Sub listener error: {e}. Retrying in 5 seconds...")
            await asyncio.sleep(5)


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    I18n.load_translations()

    # Validate JWT secret key at startup (fail fast in production)
    logger = logging.getLogger("app.startup")
    try:
        validate_jwt_secret()
    except ValueError as e:
        log_json(logger, logging.ERROR, "JWT secret validation failed", error=str(e))
        if settings.environment == "production":
            raise RuntimeError(
                f"Cannot start in production without valid JWT secret: {e}"
            )
        else:
            log_json(
                logger,
                logging.WARNING,
                "Authentication features will not work properly",
            )

    # Validate OIDC asymmetric algorithm allowlist at startup
    try:
        validate_oidc_algorithms()
    except ValueError as e:
        log_json(
            logger,
            logging.ERROR,
            "OIDC algorithm allowlist validation failed",
            error=str(e),
        )
        if settings.environment == "production":
            raise RuntimeError(
                f"Cannot start in production with invalid OIDC_ALLOWED_ALGORITHMS: {e}"
            )

    # Validate IP_SALT length in production for HMAC-SHA256 IP hashing
    if len(settings.ip_salt or "") < 32:
        if settings.environment == "production":
            log_json(
                logger,
                logging.ERROR,
                "IP_SALT validation failed",
                error="IP_SALT must be at least 32 characters in production",
            )
            raise RuntimeError(
                "Cannot start in production without a >=32-character IP_SALT"
            )
        log_json(
            logger,
            logging.WARNING,
            "IP_SALT is unset or shorter than 32 characters (acceptable only outside production)",
        )

    # Validate UserCheck signup domain gate config & API key (fail fast in production)
    monthly_credits_remaining = None
    try:
        validate_usercheck_config()
    except ValueError as e:
        log_json(
            logger, logging.ERROR, "UserCheck config validation failed", error=str(e)
        )
        if settings.environment == "production":
            raise RuntimeError(
                f"Cannot start in production without valid UserCheck API key: {e}"
            )
    else:
        if settings.usercheck_enabled:
            try:
                monthly_credits_remaining = await probe_usercheck_status()
            except PermissionError as e:
                log_json(
                    logger,
                    logging.ERROR,
                    "UserCheck API key rejected by upstream /status",
                    error=str(e),
                )
                if settings.environment == "production":
                    raise RuntimeError(
                        f"Cannot start in production with rejected UserCheck API key: {e}"
                    )
    log_json(
        logger,
        logging.INFO,
        "UserCheck signup domain gate status",
        usercheck_enabled=settings.usercheck_enabled,
        monthly_credits_remaining=monthly_credits_remaining,
    )

    # Initialize SQLAlchemy (replaces db_manager.connect_to_storage())
    await init_db()

    # Seed system configurations & load runtime log_level
    try:
        from app.db.seeds import seed_system_configs
        from app.db import session as db_session
        from app.db.repositories.system_configs_repository import (
            SystemConfigsRepository,
        )

        async with db_session.async_session_factory() as session:
            await seed_system_configs(session)
            repo = SystemConfigsRepository(session)
            log_level_val = await repo.get_value("sys_log_level", settings.log_level)
            if log_level_val:
                new_level = getattr(logging, log_level_val.upper(), logging.INFO)
                logging.getLogger().setLevel(new_level)
                log_json(
                    logger,
                    logging.INFO,
                    f"Applied system_configs log_level: {log_level_val.upper()}",
                )
    except Exception as exc:
        logger = logging.getLogger("app.startup")
        log_json(logger, logging.ERROR, "System config seeding failed", error=str(exc))

    # Initialize ADK DatabaseSessionService for conversation persistence
    try:
        from google.adk.sessions import DatabaseSessionService
        from app.db.session import engine

        adk_session_service = DatabaseSessionService(db_engine=engine)
        await adk_session_service.prepare_tables()
        app.state.adk_session_service = adk_session_service
        log_json(
            logger, logging.INFO, "ADK DatabaseSessionService initialized successfully"
        )
    except Exception as exc:
        log_json(
            logger,
            logging.WARNING,
            "ADK DatabaseSessionService initialization skipped/failed",
            error=str(exc),
        )
        app.state.adk_session_service = None

    # Initialize shared ARQ Redis pool for background job dispatch (e.g. rag_eval_job)
    shared_arq_pool = None
    try:
        import arq
        from app.services.chat.orchestrator import set_shared_arq_pool

        shared_arq_pool = await arq.create_pool(
            arq.connections.RedisSettings.from_dsn(settings.redis_url)
        )
        set_shared_arq_pool(shared_arq_pool)
        log_json(logger, logging.INFO, "Shared ARQ Redis pool initialized")
    except Exception as exc:
        log_json(
            logger,
            logging.WARNING,
            "Shared ARQ Redis pool initialization skipped",
            error=str(exc),
        )

    # Start Redis Pub/Sub background listener task
    import asyncio

    listener_task = asyncio.create_task(redis_pubsub_listener())

    yield

    # Cancel listener task on shutdown
    listener_task.cancel()
    try:
        await listener_task
    except asyncio.CancelledError:
        pass

    if shared_arq_pool is not None:
        try:
            from app.services.chat.orchestrator import set_shared_arq_pool

            set_shared_arq_pool(None)
            await shared_arq_pool.aclose()
        except Exception:
            pass

    # Cleanup SQLAlchemy engine
    await close_db()


app = FastAPI(
    title=settings.project_name,
    lifespan=lifespan,
    docs_url=None if settings.environment == "production" else "/docs",
    redoc_url=None if settings.environment == "production" else "/redoc",
    openapi_url=None if settings.environment == "production" else "/openapi.json",
)

# Trust X-Forwarded-For from Nginx / Docker bridge proxy networks so request.client.host
# returns the real client IP everywhere, including slowapi rate limiting.
_trusted_hosts = [
    h.strip() for h in settings.trusted_proxy_hosts.split(",") if h.strip()
] or ["127.0.0.1", "::1"]
app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=_trusted_hosts)


# Global exception handler to capture and log any unhandled exceptions
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    import traceback
    from fastapi.responses import JSONResponse

    logger = logging.getLogger("app.error")
    log_json(
        logger,
        logging.ERROR,
        "Unhandled server exception",
        method=request.method,
        path=request.url.path,
        error=str(exc),
        traceback=traceback.format_exc(),
    )

    # Return error detail in development/editor environments
    # In production, we keep it generic to avoid leaking system info
    detail = (
        str(exc) if settings.environment != "production" else "Internal Server Error"
    )
    return JSONResponse(status_code=500, content={"detail": detail})


def _rate_limit_key(request: Request) -> str:
    """Key rate limits by worker ID for trusted CLI/staff calls so shared-NAT workers don't collide."""
    if is_staff_or_cli_request(request):
        worker_name = match_cli_api_key(request.headers.get("X-Kitabim-CLI-Key"))
        return f"staff:{worker_name or request.headers.get('Authorization', '')[-16:]}"
    return get_remote_address(request)


# Initialize rate limiter
limiter = Limiter(key_func=_rate_limit_key)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)


@app.middleware("http")
async def add_language_header(request: Request, call_next):
    lang = (
        request.headers.get("Accept-Language", "ug").split(",")[0].split("-")[0].lower()
    )
    if lang in ("uly", "cyr"):
        lang = "ug"
    elif lang not in ["ug", "en"]:
        lang = "ug"
    set_current_lang(lang)
    response = await call_next(request)
    return response


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    """Add security headers to all responses"""
    response = await call_next(request)

    # Security headers — always set for defense-in-depth
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"

    # X-XSS-Protection is deprecated and can trigger "Reduced Protections"
    # warnings in Safari 17+. Modern browsers use CSP for this purpose.
    # response.headers["X-XSS-Protection"] = "1; mode=block" (REMOVED)

    # Permissions-Policy to restrict sensitive features
    response.headers["Permissions-Policy"] = (
        "camera=(), microphone=(), geolocation=(), interest-cohort=()"
    )

    if settings.environment == "production":
        # HSTS set here for backends not behind Nginx (e.g. direct access).
        # Nginx also sets it — duplicate headers are harmless; missing it is not.
        response.headers["Strict-Transport-Security"] = (
            "max-age=31536000; includeSubDomains"
        )

    # Swagger UI loads assets from cdn.jsdelivr.net — skip strict CSP for docs paths.
    if request.url.path not in ("/docs", "/redoc", "/openapi.json"):
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline' https://accounts.google.com https://challenges.cloudflare.com; "
            "style-src 'self' 'unsafe-inline' https:; "
            "img-src 'self' data: https:; "
            "font-src 'self' data: https:; "
            "media-src 'self' blob:; "
            "connect-src 'self' https://accounts.google.com https://graph.facebook.com https://challenges.cloudflare.com; "
            "frame-src 'self' https://accounts.google.com https://challenges.cloudflare.com; "
            "object-src 'none';"
        )
    return response


# Request context & ID middleware - REGISTERED LAST to be OUTERMOST
@app.middleware("http")
async def add_request_id(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    token = request_id_var.set(request_id)
    response = None
    logger = logging.getLogger("app.request")
    log_json(
        logger,
        logging.INFO,
        "Request started",
        method=request.method,
        path=request.url.path,
    )
    try:
        response = await call_next(request)
        return response
    except Exception as exc:
        import traceback

        log_json(
            logger,
            logging.ERROR,
            "Request failed with unhandled exception",
            method=request.method,
            path=request.url.path,
            error=str(exc),
            traceback=traceback.format_exc(),
        )
        raise  # Re-raise to let the global exception handler deal with it
    finally:
        if response is not None:
            response.headers["X-Request-ID"] = request_id
            log_json(
                logger,
                logging.INFO,
                "Request completed",
                method=request.method,
                path=request.url.path,
                status_code=response.status_code,
            )
        request_id_var.reset(token)


# Security/Noise reduction middleware - MUST be outer than request_id to block noise
@app.middleware("http")
async def block_noisy_requests(request: Request, call_next):
    """
    Blocks common crawler/scanner paths to reduce noise in logs and save resources.
    Returns 404 for known forbidden prefixes or specific noisy paths.
    """
    path = request.url.path

    # Check prefixes
    blocked_prefixes = [
        p.strip() for p in settings.security_block_prefixes.split(",") if p.strip()
    ]
    for prefix in blocked_prefixes:
        if path.startswith(prefix):
            # We log it as a scan attempt at WARNING level, but return early
            # so the main request-id middleware doesn't log it as a normal request.
            logger = logging.getLogger("app.security")
            log_json(
                logger,
                logging.WARNING,
                "Crawler/Scanner path blocked",
                method=request.method,
                path=path,
                ip=request.client.host if request.client else "unknown",
            )
            return JSONResponse(status_code=404, content={"detail": "Not Found"})

    # Check exact paths
    blocked_paths = [
        p.strip() for p in settings.security_block_paths.split(",") if p.strip()
    ]
    if path in blocked_paths:
        logger = logging.getLogger("app.security")
        log_json(
            logger,
            logging.WARNING,
            "Crawler/Scanner path blocked",
            method=request.method,
            path=path,
            ip=request.client.host if request.client else "unknown",
        )
        return JSONResponse(status_code=404, content={"detail": "Not Found"})

    return await call_next(request)


# CORS Configuration - Allow only specific origins
allowed_origins = [
    origin.strip() for origin in settings.cors_origins.split(",") if origin.strip()
]
_allowed_origins_set = frozenset(allowed_origins)

_SECURITY_FLAGS_CACHE: tuple[float, bool, bool] = (0.0, False, False)
_SECURITY_FLAGS_TTL_SEC = 15.0


async def _get_runtime_security_flags() -> tuple[bool, bool]:
    """Return cached (turnstile_enabled, enforce_get_attestation) from system_configs."""
    global _SECURITY_FLAGS_CACHE
    now_mono = time.monotonic()
    cached_ts, cached_turnstile, cached_enforce_get = _SECURITY_FLAGS_CACHE
    if now_mono - cached_ts < _SECURITY_FLAGS_TTL_SEC:
        return cached_turnstile, cached_enforce_get

    turnstile_enabled = False
    enforce_get = False
    try:
        from app.db import session as db_session
        from app.db.repositories.system_configs_repository import (
            SystemConfigsRepository,
        )

        if db_session.async_session_factory is not None:
            async with db_session.async_session_factory() as session:
                repo = SystemConfigsRepository(session)
                t_raw = await repo.get_value("security_turnstile_enabled", "false")
                g_raw = await repo.get_value(
                    "security_enforce_get_attestation", "false"
                )
                turnstile_enabled = str(t_raw or "false").strip().lower() in (
                    "true",
                    "1",
                    "yes",
                )
                enforce_get = str(g_raw or "false").strip().lower() in (
                    "true",
                    "1",
                    "yes",
                )
    except Exception:
        pass

    _SECURITY_FLAGS_CACHE = (now_mono, turnstile_enabled, enforce_get)
    return turnstile_enabled, enforce_get


def _is_valid_web_clearance(request: Request) -> bool:
    raw = request.cookies.get("kitabim_web_clearance") or request.headers.get(
        "X-Kitabim-Web-Clearance"
    )
    if not raw:
        return False
    try:
        decode_jwt(raw, expected_type="web_clearance")
        return True
    except (TokenExpiredError, TokenInvalidError):
        return False


# Unified Multi-Client Verification Gate (iOS App Attest, Web Browser, Staff CLI)
@app.middleware("http")
async def enforce_app_id(request: Request, call_next):
    """
    Verifies that /api/* requests originate from an authorized client channel:
      1. Native App (iOS/Android): valid X-Kitabim-Client-Token (App Attest or Play Integrity JWT) or non-prod debug token
      2. Staff / kitabim-ocr CLI: valid admin/editor Bearer JWT or named X-Kitabim-CLI-Key
      3. Web Browser: X-Kitabim-Client: web + Origin/Sec-Fetch-Site (+ Turnstile cookie when enabled)
      4. Legacy transition fallback: X-Kitabim-App-Id == settings.security_app_id
    """
    path = request.url.path
    if not path.startswith("/api/"):
        return await call_next(request)

    if request.method in ("OPTIONS", "HEAD"):
        return await call_next(request)

    exempt_prefixes = (
        "/api/covers/",
        "/api/share/",
        "/api/attest/",
        "/api/auth/refresh",
        "/api/auth/google/",
        "/api/auth/facebook/",
        "/api/auth/twitter/",
        "/api/auth/instagram/",
        "/api/auth/apple/",
    )
    if any(path.startswith(p) for p in exempt_prefixes):
        return await call_next(request)

    if request.method == "GET":
        if path in ("/api/config", "/api/auth/health") or (
            path.startswith("/api/books/") and path.endswith("/download")
        ):
            return await call_next(request)

        _, enforce_get = await _get_runtime_security_flags()
        if not enforce_get:
            return await call_next(request)

    # Channel 1: native client JWT (or non-production Simulator debug token)
    native_token = request.headers.get("X-Kitabim-Client-Token")
    if native_token:
        try:
            payload = decode_jwt(native_token.strip(), expected_type="client_attest")
            if payload.get("client") == "ios" or (
                payload.get("client") == "android"
                and settings.android_package_name
                and payload.get("sub") == settings.android_package_name
            ):
                return await call_next(request)
        except (TokenExpiredError, TokenInvalidError):
            pass

    if settings.environment != "production" and settings.ios_attest_debug_token:
        debug_tok = request.headers.get("X-Kitabim-Debug-Token")
        if debug_tok and secrets.compare_digest(
            debug_tok.strip(), settings.ios_attest_debug_token
        ):
            return await call_next(request)

    # Channel 2: Staff / Local kitabim-ocr CLI (Admin/Editor Bearer JWT or named CLI API key)
    if is_staff_or_cli_request(request):
        worker_name = match_cli_api_key(request.headers.get("X-Kitabim-CLI-Key"))
        if worker_name:
            request.state.cli_worker_id = worker_name
        return await call_next(request)

    # Operator cache invalidation token exemption
    if path.startswith("/api/cache/") and settings.operator_token:
        op_tok = request.headers.get("X-Operator-Token")
        if op_tok and secrets.compare_digest(op_tok, settings.operator_token):
            return await call_next(request)

    # Channel 3: Web Browser SPA (X-Kitabim-Client: web + Origin / Sec-Fetch-Site)
    if request.headers.get("X-Kitabim-Client") == "web":
        origin = request.headers.get("Origin")
        sec_fetch_site = request.headers.get("Sec-Fetch-Site")
        origin_ok = (bool(origin) and origin in _allowed_origins_set) or (
            not origin and sec_fetch_site == "same-origin"
        )
        if origin_ok:
            if settings.turnstile_secret_key:
                turnstile_enabled, _ = await _get_runtime_security_flags()
                if turnstile_enabled and not _is_valid_web_clearance(request):
                    return JSONResponse(
                        status_code=403,
                        content={"detail": "Unauthorized: Web bot clearance required"},
                    )
            return await call_next(request)

    # Legacy transition fallback (when SECURITY_APP_ID is configured)
    app_id = request.headers.get("X-Kitabim-App-Id")
    expected_app_id = settings.security_app_id
    if app_id and expected_app_id and secrets.compare_digest(app_id, expected_app_id):
        return await call_next(request)

    logger = logging.getLogger("app.security")
    log_json(
        logger,
        logging.WARNING,
        "Unauthorized client: Failed multi-client verification",
        method=request.method,
        path=path,
        ip=request.client.host if request.client else "unknown",
    )
    return JSONResponse(
        status_code=403,
        content={
            "detail": "Unauthorized: Request must originate from an authorized client"
        },
    )


verify_client = enforce_app_id


app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"],
    allow_headers=[
        "Content-Type",
        "Authorization",
        "Accept-Language",
        "X-Request-ID",
        "X-Kitabim-App-Id",
        "X-Kitabim-Client",
        "X-Kitabim-Client-Token",
        "X-Kitabim-Debug-Token",
        "X-Kitabim-CLI-Key",
        "X-Kitabim-Web-Clearance",
    ],
    expose_headers=[
        "X-Request-ID",
        "X-TTS-Cache",
        "X-TTS-Sample-Rate",
        "X-TTS-Duration-Sec",
        "X-TTS-Truncated",
        "X-TTS-Content-Hash",
        "X-TTS-Cost-Usd",
        "X-TTS-Input-Tokens",
        "X-TTS-Output-Tokens",
    ],
)


@app.get("/api/covers/{book_id}.jpg")
async def get_cover(book_id: str, request: Request):
    local_path = settings.covers_dir / f"{book_id}.jpg"
    if local_path.exists():
        return FileResponse(local_path)

    # Try storage
    remote_path = f"covers/{book_id}.jpg"
    if storage.exists(remote_path):
        # We can either download and serve, or redirect to GCS
        if settings.storage_backend == "gcs":
            url = storage.get_public_url(remote_path)
            # Pass through only the cache-busting 'v' param — never forward arbitrary params
            v = request.query_params.get("v")
            if v:
                from urllib.parse import urlencode

                url += f"?{urlencode({'v': v})}"
            return RedirectResponse(url)
        else:
            await storage.download_file(remote_path, local_path)
            return FileResponse(local_path)

    raise HTTPException(status_code=404, detail=t("errors.cover_not_found"))


# Keep the mount for legacy/local if needed, but the route above takes precedence
app.mount("/api/covers", StaticFiles(directory=str(settings.covers_dir)), name="covers")

app.include_router(auth_router.router, prefix="/api/auth", tags=["auth"])
app.include_router(attest_router.router, prefix="/api/attest", tags=["attest"])
app.include_router(users_router.router, prefix="/api/users", tags=["users"])
app.include_router(books_router.router, prefix="/api/books", tags=["books"])
app.include_router(bookmarks_router.router, prefix="/api/bookmarks", tags=["bookmarks"])
app.include_router(chat_router.router, prefix="/api/chat", tags=["chat"])
app.include_router(ai_router.router, prefix="/api/ai", tags=["ai"])
app.include_router(
    system_configs_router.router, prefix="/api/system-configs", tags=["system-configs"]
)
app.include_router(stats_router.router, prefix="/api/stats", tags=["stats"])
app.include_router(contact_router.router, prefix="/api/contact", tags=["contact"])
app.include_router(spell_check_router.router, prefix="/api/books", tags=["spell-check"])
app.include_router(
    auto_correct_rules_router.router, prefix="/api", tags=["spell-check"]
)
app.include_router(dictionary_router.router, prefix="/api", tags=["dictionary"])
app.include_router(words_router.router, prefix="/api", tags=["words"])
app.include_router(synonyms_router.router, prefix="/api", tags=["synonyms"])
app.include_router(
    history_dictionary_router.router, prefix="/api", tags=["history-dictionary"]
)
app.include_router(
    names_dictionary_router.router, prefix="/api", tags=["names-dictionary"]
)
app.include_router(
    english_uyghur_router.router, prefix="/api", tags=["english-uyghur-dictionary"]
)
app.include_router(share_router.router, prefix="/api/share", tags=["share"])
app.include_router(cache_router.router, prefix="/api/cache", tags=["cache"])
app.include_router(questions_router.router, prefix="/api/questions", tags=["questions"])
app.include_router(proverbs_router.router, prefix="/api", tags=["proverbs"])
app.include_router(quran_router.router, prefix="/api", tags=["quran"])
app.include_router(
    graph_admin_router.router, prefix="/api/admin/graph", tags=["graph-admin"]
)
app.include_router(tts_router.router, prefix="/api/tts", tags=["tts"])


@app.get("/api/config")
async def get_public_config(session: AsyncSession = Depends(get_session)):
    """Public endpoint — returns public configuration like collectionPageSize."""
    from app.db.repositories.system_configs_repository import SystemConfigsRepository

    repo = SystemConfigsRepository(session)
    collection_page_size_str = await repo.get_value("sys_collection_page_size", "40")
    try:
        collection_page_size = int(collection_page_size_str)
    except (ValueError, TypeError):
        collection_page_size = 40

    show_chat_cost_str = await repo.get_value("rag_chat_cost_enabled", "true")
    show_chat_cost = show_chat_cost_str.lower() in ("true", "1", "yes")

    tts_enabled_str = await repo.get_value("tts_enabled", "true")
    tts_enabled = str(tts_enabled_str or "false").strip().lower() in (
        "true",
        "1",
        "yes",
    )

    max_upload_mb_str = await repo.get_value(
        "sys_max_book_upload_mb", str(settings.max_book_upload_bytes // (1024 * 1024))
    )
    try:
        max_upload_mb = int(max_upload_mb_str)
    except (ValueError, TypeError):
        max_upload_mb = settings.max_book_upload_bytes // (1024 * 1024)

    turnstile_enabled_str = await repo.get_value("security_turnstile_enabled", "false")
    turnstile_enabled = bool(settings.turnstile_site_key) and (
        str(turnstile_enabled_str or "false").strip().lower() in ("true", "1", "yes")
    )

    return {
        "collectionPageSize": collection_page_size,
        "showChatCost": show_chat_cost,
        "ttsEnabled": tts_enabled,
        "maxUploadMb": max_upload_mb,
        "turnstileEnabled": turnstile_enabled,
        "turnstileSiteKey": settings.turnstile_site_key if turnstile_enabled else "",
    }


@app.get("/")
async def root():
    return {"message": "Welcome to Kitabim.AI API"}


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/ready")
async def ready():
    from app.db.session import get_engine
    from sqlalchemy import text

    try:
        engine = get_engine()
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception as exc:
        detail = (
            "Database not ready"
            if settings.environment == "production"
            else f"Database not ready: {exc}"
        )
        raise HTTPException(status_code=503, detail=detail)
    return {"status": "ready"}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000)
