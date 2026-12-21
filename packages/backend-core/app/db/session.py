"""SQLAlchemy async session configuration and management"""

from __future__ import annotations

import logging
import ssl
from urllib.parse import urlparse, urlunparse
from typing import AsyncGenerator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    create_async_engine,
    async_sessionmaker,
    AsyncEngine,
)
from app.core.config import settings
from app.utils.observability import log_json


# Global engine and session factory
engine: AsyncEngine | None = None
async_session_factory: async_sessionmaker[AsyncSession] | None = None

logger = logging.getLogger("app.db")


def get_database_url() -> str:
    """
    Convert DATABASE_URL to async format for SQLAlchemy.

    PostgreSQL URLs must use postgresql+asyncpg:// driver.
    """
    url = settings.database_url

    if not url:
        raise ValueError("DATABASE_URL environment variable is required")

    # Convert postgresql:// to postgresql+asyncpg://
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+asyncpg://")

    return url


def build_db_ssl_context() -> ssl.SSLContext | None:
    """
    Build an asyncpg SSLContext from DB_SSL_MODE and DB_SSL_ROOT_CERT.

    Modes:
      - "" / "disable": Return None (default local TCP or URL query behavior).
      - "require": Encrypt transport via TLS (>=1.2, prefers TLS 1.3 + OpenSSL 3.5 PQC KEM)
        without hostname checks; verifies CA if DB_SSL_ROOT_CERT is provided.
      - "verify-ca": Require DB_SSL_ROOT_CERT and verify CA chain without hostname matching
        (recommended for Cloud SQL private IP where cert CN is project:instance).
      - "verify-full": Verify CA chain and server hostname.
    """
    mode = (settings.db_ssl_mode or "").strip().lower()
    if not mode or mode in ("disable", "false", "0", "off"):
        return None
    if mode not in ("require", "verify-ca", "verify-full"):
        raise ValueError(
            f"Unsupported DB_SSL_MODE '{settings.db_ssl_mode}'. "
            "Expected one of: disable, require, verify-ca, verify-full."
        )

    cafile = (settings.db_ssl_root_cert or "").strip() or None
    if mode == "verify-ca" and not cafile:
        raise ValueError("DB_SSL_ROOT_CERT must be set when DB_SSL_MODE=verify-ca")

    if mode == "require" and not cafile:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    else:
        ctx = ssl.create_default_context(ssl.Purpose.SERVER_AUTH, cafile=cafile)
        # Python 3.13 enables VERIFY_X509_STRICT by default, which rejects Google Cloud SQL
        # GOOGLE_MANAGED_INTERNAL_CA certificates that omit the RFC 5280 Authority Key Identifier extension.
        # Restrict this relaxation to verify-ca so verify-full keeps strict RFC 5280 verification enabled.
        if mode == "verify-ca" and hasattr(ssl, "VERIFY_X509_STRICT"):
            ctx.verify_flags &= ~ssl.VERIFY_X509_STRICT
        if mode in ("require", "verify-ca"):
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_REQUIRED
        else:
            ctx.check_hostname = True
            ctx.verify_mode = ssl.CERT_REQUIRED

    ctx.minimum_version = ssl.TLSVersion.TLSv1_2

    client_cert = (settings.db_ssl_cert or "").strip()
    client_key = (settings.db_ssl_key or "").strip()
    if client_cert:
        ctx.load_cert_chain(certfile=client_cert, keyfile=client_key or None)

    return ctx


async def init_db(service_name: str = "backend") -> None:
    """
    Initialize database engine and session factory.

    Called from FastAPI lifespan on application startup or worker startup.

    Args:
        service_name: "backend" or "worker" - determines pool size and app name
    """
    global engine, async_session_factory

    database_url = get_database_url()

    parsed = urlparse(database_url)
    safe_url = urlunparse(
        parsed._replace(
            netloc=parsed.netloc.replace(f":{parsed.password}@", ":***@")
            if parsed.password
            else parsed.netloc
        )
    )

    # Use service-specific pool configuration
    if service_name == "worker":
        pool_size = settings.worker_db_pool_size
        max_overflow = settings.worker_db_max_overflow
        app_name = "kitabim-ai-worker"
    else:
        pool_size = settings.db_pool_size
        max_overflow = settings.db_max_overflow
        app_name = "kitabim-ai-backend"

    ssl_context = build_db_ssl_context()
    connect_args: dict[str, object] = {
        "server_settings": {"application_name": app_name},
        "command_timeout": settings.db_query_timeout,
    }
    if ssl_context is not None:
        connect_args["ssl"] = ssl_context

    log_json(
        logger,
        logging.INFO,
        "Initializing SQLAlchemy",
        url=safe_url,
        service=service_name,
        pool_size=pool_size,
        max_overflow=max_overflow,
        ssl_mode=settings.db_ssl_mode or "default",
    )

    # Create async engine
    engine = create_async_engine(
        database_url,
        echo=False,  # Set to True for SQL query logging
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_timeout=60,  # Timeout waiting for connection from pool (seconds)
        pool_pre_ping=True,  # Verify connections before using
        pool_recycle=3600,  # Recycle connections after 1 hour
        connect_args=connect_args,
    )

    # Create session factory
    async_session_factory = async_sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False,  # Don't expire objects after commit
        autocommit=False,
        autoflush=False,
    )

    # Test connection
    try:
        async with engine.begin() as conn:
            result = await conn.execute(text("SELECT version()"))
            version = result.scalar()
            log_json(
                logger,
                logging.INFO,
                "SQLAlchemy connected",
                version=version[:50] if version else "unknown",
            )
    except Exception as exc:
        log_json(logger, logging.ERROR, "SQLAlchemy connection failed", error=str(exc))
        raise


async def close_db() -> None:
    """
    Close database engine and dispose of connection pool.

    Called from FastAPI lifespan on application shutdown.
    """
    global engine
    if engine:
        log_json(logger, logging.INFO, "Closing SQLAlchemy engine")
        await engine.dispose()
        engine = None

    try:
        from app.db.repositories.graph_repository import GraphRepository

        await GraphRepository.close_driver()
    except Exception as exc:
        log_json(
            logger,
            logging.WARNING,
            "Failed to close graph driver during close_db",
            error=str(exc),
        )


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """
    FastAPI dependency for getting database session.

    Provides automatic session management with commit/rollback.

    Usage:
        @router.get("/books")
        async def get_books(session: AsyncSession = Depends(get_session)):
            result = await session.execute(select(Book))
            books = result.scalars().all()
            return books

    The session is automatically committed on success and rolled back on error.
    """
    if async_session_factory is None:
        raise RuntimeError("Database not initialized. Call init_db() first.")

    async with async_session_factory() as session:
        try:
            yield session
            # Auto-commit is handled per-endpoint (explicit commits needed)
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


def get_engine() -> AsyncEngine:
    """Get the global engine instance (for raw SQL if needed)"""
    if engine is None:
        raise RuntimeError("Database not initialized. Call init_db() first.")
    return engine
