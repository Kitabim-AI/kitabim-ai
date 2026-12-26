"""
Book Metadata Translation Service — automatically translates Uyghur book titles
(`books.title_en`) and transliterates author names (`books.author_en`) into
English / Latin script using Gemini structured JSON output.

Designed to be called periodically by `summary_scanner` (for books missing
`title_en` or `author_en`, e.g., after an editor adds an author to a local-client
upload or renames a title).
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Tuple

from google import genai
from google.genai import types
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.repositories.system_configs_repository import SystemConfigsRepository
from app.services.cache_service import cache_service
from app.utils.observability import log_json

logger = logging.getLogger("app.services.book_metadata_translation_service")

DEFAULT_METADATA_TRANSLATION_MODEL = "gemini-4-carbon"
DEFAULT_METADATA_BATCH_LIMIT = 25

TITLE_TRANSLATION_PROMPT_HEADER = """You are a senior Uyghur-to-English literary translator and bibliographer for an Uyghur digital library.

Translate each Uyghur book title below into accurate, natural English (`title_en`). Input titles are in Uyghur (Arabic script); output values must be in English (Latin script only).
Use the optional `hint` (opening excerpt of the book's English summary) and `author` to recognize:
- Translated world classics: use the canonical English title (e.g., "One Hundred Years of Solitude", "Crime and Punishment", "The Odyssey", "Baburnama", "Kalila and Dimna").
- Uyghur original works / history / poetry / medicine: produce a clean, faithful, idiomatic publication-grade English title matching the terminology in the hint when present.
- Preserve volume/part indicators ONLY if they are part of the title string itself (do NOT add "(Volume 1)" if not in the title).
- Keep the exact numeric `id` for every entry. Return ONLY the JSON array matching the schema.

Items:
"""

AUTHOR_TRANSLITERATION_PROMPT_HEADER = """You are a senior Uyghur-to-English bibliographer and transliterator for an Uyghur digital library.

Input author names are in Uyghur (Arabic script). Transliterate or render each author name below into a clean, standard Latin-script English form (`author_en`).
- For famous international / historical authors (e.g., Tolstoy, Dostoevsky, Orwell, Stephen Hawking, Victor Hugo, Mark Twain, Mahmud al-Kashgari, Alisher Navoi, Ibn Fadlan, Rumi), use the standard widely recognized English name.
- For Uyghur authors, use clean, consistent modern Uyghur Latin transliteration (e.g., "Zordun Sabir", "Abdurehim Ötkür", "Memtimin Hoshur", "Jalalidin Behram", "Abduwali Eli").
- For Chinese authors, use standard Pinyin without tone marks (e.g., "Jiang Rong", "Liu Zixiao").
- Keep multiple authors separated by ", ".
- Keep the exact numeric `id` for every entry. Return ONLY the JSON array matching the schema.

Items:
"""


def _get_genai_client() -> genai.Client:
    return genai.Client(api_key=settings.gemini_api_key)


def _metadata_thinking_config(model_name: str) -> dict:
    clean = (
        model_name.replace("models/", "", 1)
        if model_name.startswith("models/")
        else model_name
    ).lower()
    if any(
        tag in clean
        for tag in ("gemini-4", "3.1-pro", "3-pro", "3.7", "3.8", "3.1", "3.6")
    ):
        return {"thinking_level": "LOW"}
    return {}


def _build_array_schema(value_key: str) -> types.Schema:
    return types.Schema(
        type=types.Type.ARRAY,
        items=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "id": types.Schema(type=types.Type.INTEGER),
                value_key: types.Schema(type=types.Type.STRING),
            },
            required=["id", value_key],
            property_ordering=["id", value_key],
        ),
    )


def _build_generation_config(
    model_name: str, value_key: str
) -> types.GenerateContentConfig:
    thinking_kwargs = _metadata_thinking_config(model_name)
    cfg_kwargs: Dict[str, Any] = {
        "temperature": 0.1,
        "response_mime_type": "application/json",
        "response_schema": _build_array_schema(value_key),
    }
    if thinking_kwargs:
        cfg_kwargs["thinking_config"] = types.ThinkingConfig(**thinking_kwargs)
    return types.GenerateContentConfig(**cfg_kwargs)


def _parse_translation_array(
    raw_text: str,
    keys: List[str],
    value_key: str,
) -> Dict[str, str]:
    if not raw_text or not raw_text.strip():
        return {}
    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError:
        return {}
    if not isinstance(data, list):
        return {}
    mapped: Dict[str, str] = {}
    for entry in data:
        if not isinstance(entry, dict):
            continue
        idx = entry.get("id")
        raw_val = entry.get(value_key)
        val = raw_val.strip() if isinstance(raw_val, str) else ""
        if (
            isinstance(idx, int)
            and not isinstance(idx, bool)
            and 0 <= idx < len(keys)
            and val
        ):
            mapped[keys[idx]] = val
    return mapped


async def _call_translation_batch(
    client: genai.Client,
    model_name: str,
    prompt: str,
    keys: List[str],
    value_key: str,
) -> Dict[str, str]:
    if not keys:
        return {}
    cfg = _build_generation_config(model_name, value_key)
    resp = await client.aio.models.generate_content(
        model=model_name,
        contents=prompt,
        config=cfg,
    )
    return _parse_translation_array(resp.text or "", keys, value_key)


async def translate_missing_book_metadata(
    session: AsyncSession,
    *,
    limit: int = DEFAULT_METADATA_BATCH_LIMIT,
) -> Dict[str, int]:
    """Translate missing `books.title_en` and `books.author_en` for ready books.

    Uses `summary_editor_model` (default `gemini-4-carbon`) with `thinking_level='LOW'`.
    Never overwrites existing non-empty `title_en` / `author_en` values.
    """
    rows_res = await session.execute(
        text(
            """
            SELECT b.id, b.title, b.title_en, b.author, b.author_en, bs.summary_en
            FROM public.books b
            LEFT JOIN public.book_summaries bs ON bs.book_id = b.id
            WHERE b.status = 'ready'
              AND (
                (b.title IS NOT NULL AND btrim(b.title) <> '' AND (b.title_en IS NULL OR btrim(b.title_en) = ''))
                OR
                (b.author IS NOT NULL AND btrim(b.author) <> '' AND (b.author_en IS NULL OR btrim(b.author_en) = ''))
              )
            ORDER BY b.last_updated DESC NULLS LAST
            LIMIT :limit
            """
        ),
        {"limit": limit},
    )
    rows = rows_res.fetchall()
    if not rows:
        return {"titles_updated": 0, "authors_updated": 0}

    title_meta: Dict[str, Tuple[str, str]] = {}
    titles_needed: List[str] = []
    authors_needed_set: set[str] = set()
    touched_book_ids: set[str] = set()

    for bid, title, title_en, author, author_en, summary_en in rows:
        t = (title or "").strip()
        a = (author or "").strip()
        hint = (summary_en or "").strip().replace("\n", " ")[:220]
        if t:
            prev_a, prev_h = title_meta.get(t, ("", ""))
            if (not prev_h and hint) or (not prev_a and a):
                title_meta[t] = (a or prev_a, hint or prev_h)
            elif t not in title_meta:
                title_meta[t] = (a, hint)
            if not (title_en or "").strip():
                titles_needed.append(t)
                if bid:
                    touched_book_ids.add(str(bid))
        if a and not (author_en or "").strip():
            authors_needed_set.add(a)
            if bid:
                touched_book_ids.add(str(bid))

    unique_titles = sorted(set(titles_needed))
    unique_authors = sorted(authors_needed_set)
    if not unique_titles and not unique_authors:
        return {"titles_updated": 0, "authors_updated": 0}

    config_repo = SystemConfigsRepository(session)
    raw_model = (
        await config_repo.get_value("summary_editor_model")
        or DEFAULT_METADATA_TRANSLATION_MODEL
    )
    model_name = (
        raw_model.replace("models/", "", 1)
        if raw_model.startswith("models/")
        else raw_model
    )

    client = _get_genai_client()
    titles_updated = 0
    authors_updated = 0

    if unique_titles:
        title_items = [
            {
                "id": idx,
                "title_ug": t,
                "author": title_meta[t][0],
                "hint": title_meta[t][1],
            }
            for idx, t in enumerate(unique_titles)
        ]
        title_prompt = TITLE_TRANSLATION_PROMPT_HEADER + json.dumps(
            title_items, ensure_ascii=False
        )
        title_map = await _call_translation_batch(
            client, model_name, title_prompt, unique_titles, "title_en"
        )
        for t_ug, t_en in title_map.items():
            res = await session.execute(
                text(
                    """
                    UPDATE public.books
                    SET title_en = :title_en
                    WHERE btrim(title) = :title_ug
                      AND (title_en IS NULL OR btrim(title_en) = '')
                    """
                ),
                {"title_en": t_en, "title_ug": t_ug},
            )
            titles_updated += res.rowcount or 0

    if unique_authors:
        author_items = [
            {"id": idx, "author_ug": a} for idx, a in enumerate(unique_authors)
        ]
        author_prompt = AUTHOR_TRANSLITERATION_PROMPT_HEADER + json.dumps(
            author_items, ensure_ascii=False
        )
        author_map = await _call_translation_batch(
            client, model_name, author_prompt, unique_authors, "author_en"
        )
        for a_ug, a_en in author_map.items():
            res = await session.execute(
                text(
                    """
                    UPDATE public.books
                    SET author_en = :author_en
                    WHERE btrim(author) = :author_ug
                      AND (author_en IS NULL OR btrim(author_en) = '')
                    """
                ),
                {"author_en": a_en, "author_ug": a_ug},
            )
            authors_updated += res.rowcount or 0

    if titles_updated or authors_updated:
        await session.commit()
        for bid in touched_book_ids:
            try:
                await cache_service.delete(f"book:{bid}")
            except Exception:
                pass
        try:
            await cache_service.bump_namespace_version("books:list")
        except Exception:
            pass
        log_json(
            logger,
            logging.INFO,
            "Auto-translated missing book metadata",
            model=model_name,
            titles_requested=len(unique_titles),
            authors_requested=len(unique_authors),
            titles_updated=titles_updated,
            authors_updated=authors_updated,
        )

    return {
        "titles_updated": titles_updated,
        "authors_updated": authors_updated,
    }
