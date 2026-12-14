from __future__ import annotations

import logging
import os
import time
from pathlib import Path

import httpx

logger = logging.getLogger("kitabim_ocr_client.engine.dictionary")

DEFAULT_CACHE_DIR = Path.home() / ".cache" / "kitabim-ocr"
WORDS_CACHE_FILE = DEFAULT_CACHE_DIR / "words_dict.txt"
PROTECTED_WORDS_CACHE_FILE = DEFAULT_CACHE_DIR / "protected_words.txt"
CACHE_TTL_SECONDS = 7 * 86400  # 7 days
# The full words bundle (~1.5M words) routinely takes longer than 15s.
FETCH_TIMEOUT_SECONDS = 120.0
# With no dictionary at all, wait this long before trying the download again
# rather than retrying on every page (or never, for the rest of the session).
FETCH_RETRY_SECONDS = 300

_MEMORY_WORDS: set[str] | None = None
_MEMORY_PROTECTED_WORDS: set[str] | None = None
_LAST_FAILED_FETCH: float | None = None


def get_default_words_cache_path() -> Path:
    cache_dir = os.environ.get("KITABIM_CACHE_DIR")
    if cache_dir:
        return Path(cache_dir).expanduser() / "words_dict.txt"
    if not WORDS_CACHE_FILE.exists():
        putuk_dir = os.environ.get("KITABIM_PUTUK_MODEL_DIR")
        if putuk_dir:
            cand = Path(putuk_dir).expanduser() / "words_dict.txt"
            if cand.exists():
                return cand
    return WORDS_CACHE_FILE


def fetch_and_cache_words(
    base_url: str | None = None,
    cache_path: Path | None = None,
    timeout: float = FETCH_TIMEOUT_SECONDS,
) -> set[str]:
    """Fetch words bundle from Kitabim API and cache to disk."""
    dest = cache_path or get_default_words_cache_path()
    raw_base = (
        base_url or os.environ.get("KITABIM_BASE_URL") or "https://kitabim.ai/api"
    ).rstrip("/")

    if raw_base.endswith("/api"):
        url = f"{raw_base}/dictionary/words-bundle"
    else:
        url = f"{raw_base}/api/dictionary/words-bundle"

    logger.info("Fetching words bundle from %s...", url)
    headers: dict[str, str] = {}
    cli_key = os.environ.get("KITABIM_CLI_KEY")
    if cli_key:
        headers["X-Kitabim-CLI-Key"] = cli_key.strip()
    app_id = os.environ.get("SECURITY_APP_ID")
    if app_id:
        headers["X-Kitabim-App-Id"] = app_id

    if "X-Kitabim-CLI-Key" not in headers:
        try:
            from kitabim_client.auth import get_valid_token, read_valid_cached_token

            raw_token_path = os.environ.get("KITABIM_TOKEN_PATH", "").strip()
            token_cfg = (
                Path(raw_token_path).expanduser()
                if raw_token_path
                else (Path.home() / ".config" / "kitabim-ocr-client" / "token.json")
            )
            api_base = url.rsplit("/dictionary/words-bundle", 1)[0]
            tok = read_valid_cached_token(token_cfg)
            if not tok and token_cfg.exists():
                tok = get_valid_token(api_base, token_cfg, headless=True)
            if tok:
                headers["Authorization"] = f"Bearer {tok}"
        except Exception as exc:
            logger.debug(
                "Proceeding without cached Bearer token for words-bundle: %s", exc
            )

    response = httpx.get(url, headers=headers, timeout=timeout, follow_redirects=True)
    if response.status_code != 200:
        raise RuntimeError(
            f"Failed to fetch words bundle: {response.status_code} {response.text[:200]}"
        )

    words_text = response.text
    dest.parent.mkdir(parents=True, exist_ok=True)
    temp_file = dest.with_suffix(".tmp")
    temp_file.write_text(words_text, encoding="utf-8")
    temp_file.replace(dest)

    words = {line.strip() for line in words_text.splitlines() if line.strip()}
    logger.info("Cached %d dictionary words to %s", len(words), dest)
    return words


def load_cached_words(cache_path: Path | None = None) -> set[str] | None:
    """Load words from local cache file if it exists."""
    dest = cache_path or get_default_words_cache_path()
    if not dest.exists():
        return None
    try:
        content = dest.read_text(encoding="utf-8")
        words = {line.strip() for line in content.splitlines() if line.strip()}
        return words
    except Exception as exc:
        logger.warning("Failed to read words cache at %s: %s", dest, exc)
        return None


def get_valid_words(
    base_url: str | None = None,
    cache_path: Path | None = None,
    force_refresh: bool = False,
    timeout: float = FETCH_TIMEOUT_SECONDS,
) -> set[str]:
    """Get valid words set, using in-memory cache, disk cache, or remote API."""
    global _MEMORY_WORDS, _LAST_FAILED_FETCH
    if _MEMORY_WORDS is not None and not force_refresh:
        return _MEMORY_WORDS
    if (
        _LAST_FAILED_FETCH is not None
        and not force_refresh
        and time.time() - _LAST_FAILED_FETCH < FETCH_RETRY_SECONDS
    ):
        return set()

    dest = cache_path or get_default_words_cache_path()
    is_stale = True
    if dest.exists():
        age = time.time() - os.path.getmtime(dest)
        if age < CACHE_TTL_SECONDS:
            is_stale = False

    if not force_refresh and not is_stale:
        cached = load_cached_words(dest)
        if cached is not None:
            _MEMORY_WORDS = cached
            return cached

    # Stale, missing, or force_refresh -> try fetching
    try:
        words = fetch_and_cache_words(
            base_url=base_url, cache_path=dest, timeout=timeout
        )
        _MEMORY_WORDS = words
        _LAST_FAILED_FETCH = None
        return words
    except Exception as exc:
        logger.warning(
            "Could not refresh words bundle from remote API (%s). Falling back to existing cache.",
            exc,
        )
        cached = load_cached_words(dest)
        if cached is not None:
            _MEMORY_WORDS = cached
            return cached
        logger.warning(
            "No words dictionary cache available. De-hyphenation is skipped "
            "until the download succeeds (next attempt in %ss).",
            FETCH_RETRY_SECONDS,
        )
        _LAST_FAILED_FETCH = time.time()
        return set()


def load_cached_protected_words(cache_path: Path | None = None) -> set[str]:
    """Load optional protected names & historical terms from local cache file."""
    global _MEMORY_PROTECTED_WORDS
    if cache_path is None and _MEMORY_PROTECTED_WORDS is not None:
        return _MEMORY_PROTECTED_WORDS

    dest = cache_path
    if dest is None:
        cache_dir = os.environ.get("KITABIM_CACHE_DIR")
        if cache_dir:
            dest = Path(cache_dir).expanduser() / "protected_words.txt"
        elif PROTECTED_WORDS_CACHE_FILE.is_file():
            dest = PROTECTED_WORDS_CACHE_FILE
        else:
            putuk_dir = os.environ.get("KITABIM_PUTUK_MODEL_DIR")
            dest = (
                Path(putuk_dir).expanduser() / "protected_words.txt"
                if putuk_dir
                else PROTECTED_WORDS_CACHE_FILE
            )
    if not dest.is_file():
        if cache_path is None:
            _MEMORY_PROTECTED_WORDS = set()
        return set()
    try:
        items = {
            ln.strip()
            for ln in dest.read_text(encoding="utf-8").splitlines()
            if ln.strip()
        }
        if cache_path is None:
            _MEMORY_PROTECTED_WORDS = items
        return items
    except Exception as exc:
        logger.warning("Failed to read protected words cache at %s: %s", dest, exc)
        return set()
