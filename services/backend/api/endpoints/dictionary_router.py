"""
Dictionary Management API — search and list entries from the new definition dictionary.
"""

from __future__ import annotations

import gzip
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel
from sqlalchemy import select, func, delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_session
from app.db.models import Dictionary, Word
from app.db.repositories.dictionary_repository import DictionaryRepository
from app.models.user import User
from app.services.cache_service import cache_service
from auth.dependencies import require_admin, require_editor

router = APIRouter()


# ── Response/Request schemas ──────────────────────────────────────────────────


class DictionaryStatsOut(BaseModel):
    total_words: int


class DictionaryEntryOut(BaseModel):
    id: int
    word: str
    definition: Optional[str] = None
    audio: Optional[str] = None

    model_config = {"from_attributes": True}


class SpellingSuggestionOut(BaseModel):
    id: int
    word: str
    score: Optional[float] = None


class SpellingCheckOut(BaseModel):
    is_known: bool
    word: Optional[str] = None
    suggestions: List[SpellingSuggestionOut]


# ── Endpoints ─────────────────────────────────────────────────────────────────


_SPELL_CHECK_CACHE_TTL = 3600


@router.get("/dictionary/check-spelling", response_model=SpellingCheckOut)
async def check_spelling(
    word: str,
    session: AsyncSession = Depends(get_session),
):
    """Check whether a Uyghur word exists in the spelling word list.

    Public read-only lookup used by the home search box's "Spell Check" tab
    and the equivalent `check_word_spelling` chat tool.
    """
    trimmed = word.strip()
    if not trimmed:
        return SpellingCheckOut(is_known=False, word=None, suggestions=[])

    version = await cache_service.get_namespace_version("words")
    cache_key = f"dict:check_spelling:v{version}:{trimmed}"
    cached = await cache_service.get(cache_key)
    if cached is not None:
        return SpellingCheckOut(**cached)

    repo = DictionaryRepository(session)
    result = await repo.check_word_spelling(trimmed)
    await cache_service.set(cache_key, result, ttl=_SPELL_CHECK_CACHE_TTL)
    return SpellingCheckOut(**result)


@router.get("/dictionary/search", response_model=List[DictionaryEntryOut])
async def search_dictionary(
    q: str,
    limit: int = Query(10, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
):
    """Search for entries in the dictionary (autocomplete)."""
    q = q.strip()
    if len(q) < 1:
        return []

    stmt = (
        select(Dictionary)
        .where(Dictionary.word.ilike(f"%{q}%"))
        .order_by(func.length(Dictionary.word), Dictionary.word)
        .limit(limit)
    )
    res = await session.execute(stmt)
    return res.scalars().all()


@router.get("/dictionary/stats", response_model=DictionaryStatsOut)
async def get_dictionary_stats(
    letter_group: Optional[str] = None,
    session: AsyncSession = Depends(get_session),
):
    """Get total entry count in the dictionary."""
    stmt = select(func.count()).select_from(Dictionary)
    if letter_group:
        stmt = stmt.where(
            func.substr(Dictionary.word, 1, len(letter_group)) == letter_group
        )
    res = await session.execute(stmt)
    return {"total_words": res.scalar() or 0}


@router.get("/dictionary/letter-groups", response_model=List[str])
async def list_letter_groups(
    session: AsyncSession = Depends(get_session),
):
    """Return all distinct first letters present in the dictionary."""
    col = func.substr(Dictionary.word, 1, 1)
    stmt = select(col).group_by(col).order_by(col)
    res = await session.execute(stmt)
    return [row for (row,) in res.all() if row]


@router.get("/dictionary", response_model=List[DictionaryEntryOut])
async def list_dictionary_entries(
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=200),
    letter_group: Optional[str] = None,
    session: AsyncSession = Depends(get_session),
):
    """List dictionary entries with pagination, sorted alphabetically."""
    stmt = select(Dictionary).order_by(Dictionary.id.asc())
    if letter_group:
        stmt = stmt.where(
            func.substr(Dictionary.word, 1, len(letter_group)) == letter_group
        )
    stmt = stmt.offset(skip).limit(limit)
    res = await session.execute(stmt)
    return res.scalars().all()


@router.delete("/dictionary/{entry_id}", status_code=204)
async def delete_dictionary_entry(
    entry_id: int,
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(require_admin),
):
    """Delete a dictionary entry (Admin only)."""
    result = await session.execute(
        delete(Dictionary).where(Dictionary.id == entry_id).returning(Dictionary.id)
    )
    if not result.fetchone():
        raise HTTPException(status_code=404, detail="Dictionary entry not found")
    await session.commit()
    return None


@router.get("/dictionary/words-bundle")
async def get_words_bundle(
    session: AsyncSession = Depends(get_session),
    current_user: User = Depends(require_editor),
):
    """Returns a gzip-compressed UTF-8 newline-delimited wordlist of all valid words.

    Used by desktop OCR client to perform fast, offline de-hyphenation.
    """
    stmt = select(Word.word).order_by(Word.word)
    res = await session.execute(stmt)
    words = res.scalars().all()
    payload = "\n".join(words).encode("utf-8")
    compressed = gzip.compress(payload)
    return Response(
        content=compressed,
        media_type="text/plain; charset=utf-8",
        headers={
            "Content-Encoding": "gzip",
            "Cache-Control": "private, max-age=604800",
        },
    )
