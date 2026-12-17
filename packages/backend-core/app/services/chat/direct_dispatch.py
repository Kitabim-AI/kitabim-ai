"""Deterministic direct tool dispatch and tiered answer-model routing.

When Stage 1.5 (`analyze_query_signals`) has already classified an unambiguous
single-tool query (`is_current_page_query`, Reader/single-book `summary`,
`dictionary` with an extracted term, or `quran` with surah/ayah/query),
executing that tool directly in Python skips both ADK `KitabimRetrievalAgent`
LLM round-trips (~16K–18K prompt tokens) with zero change in retrieved context.
"""

from __future__ import annotations

import logging
import re
from typing import Optional

from app.services.rag.agent.config import CHUNK_RESULT_TOOLS
from app.services.rag.agent.tools import _dispatch_tool_with_retry
from app.services.rag.context import QueryContext
from app.utils.observability import log_json

logger = logging.getLogger("app.services.chat.direct_dispatch")

# If a dictionary-classified query also asks how a word is used in books/novels,
# let KitabimRetrievalAgent run multi-step retrieval instead of stopping after
# the dictionary lookup.
_BOOK_USAGE_IN_DICT_QUERY_RE = re.compile(
    r"(?:كىتابلاردا|كىتابتا|ئەسەرلەردە|ئەسەردە|روماندا|تىلغا\s+ئېلىن?غان|قايسى\s+كىتاب|\bin\s+books?\b)",
    re.IGNORECASE,
)

_DICTIONARY_SUBTYPE_TOOL_MAP: dict[str, tuple[str, str]] = {
    "uyghur_definition": ("lookup_uyghur_word", "term"),
    "history_term": ("lookup_history_term", "term"),
    "english_uyghur": ("translate_english_to_uyghur", "term"),
    "spelling": ("check_word_spelling", "word"),
    "names": ("lookup_uyghur_name", "term"),
    "proverbs": ("lookup_proverbs", "term"),
    "synonyms": ("lookup_synonyms", "term"),
    "general": ("search_language_sources", "query"),
}

_FAST_ANSWER_INTENTS = frozenset({"dictionary", "quran", "summary", "catalog"})


async def try_direct_signal_retrieval(
    signals: dict,
    ctx: QueryContext,
    question: str = "",
) -> Optional[dict]:
    """Attempt deterministic single-tool execution from Stage 1.5 `signals`.

    Returns `{"tool": <name>, "result": <full_result>, "found": <int>}` when
    retrieval is completely satisfied without launching `KitabimRetrievalAgent`,
    or `None` when the query requires the full agent loop.
    """
    if not isinstance(signals, dict) or not signals:
        return None

    if signals.get("is_composite") or signals.get("is_volume_shift"):
        return None

    effective_q = str(signals.get("rewritten_question") or question or "").strip()

    # 1. Explicit current-page query in Reader mode
    if (
        signals.get("is_current_page_query") is True
        and not ctx.is_global
        and bool(ctx.book_id)
        and ctx.current_page is not None
    ):
        try:
            res = await _dispatch_tool_with_retry("get_current_page", {}, ctx)
        except Exception as exc:
            log_json(
                logger,
                logging.WARNING,
                "Direct get_current_page failed; falling back to retrieval agent",
                error=str(exc),
            )
            return None

        ctx_str = str(res.get("context") or "")
        if (
            res.get("ok")
            and ctx_str
            and not ctx_str.startswith(
                ("Current page is not available", "No text found")
            )
        ):
            return {"tool": "get_current_page", "result": res, "found": 1}
        return None

    intent = signals.get("intent")

    # 2. Unambiguous book summary query (Reader current book or Stage 1.5 single-title match)
    if intent == "summary":
        target_book_ids: list[str] = []
        matched_books = [
            b
            for b in (signals.get("matched_books") or [])
            if isinstance(b, dict) and b.get("id")
        ]
        if not ctx.is_global and ctx.book_id and not signals.get("has_title"):
            target_book_ids = [str(ctx.book_id)]
        elif signals.get("has_title") and matched_books:
            titles = {b.get("title") for b in matched_books if b.get("title")}
            if len(titles) == 1:
                target_book_ids = list(
                    dict.fromkeys(str(b["id"]) for b in matched_books)
                )

        if target_book_ids:
            try:
                res = await _dispatch_tool_with_retry(
                    "get_book_summary", {"book_ids": target_book_ids}, ctx
                )
            except Exception as exc:
                log_json(
                    logger,
                    logging.WARNING,
                    "Direct get_book_summary failed; falling back to retrieval agent",
                    error=str(exc),
                )
                return None

            found = int(res.get("found_count", 0) or 0)
            ctx_str = str(res.get("context") or "")
            has_intro = "INTRO EXCERPT" in ctx_str
            if res.get("ok") and (found > 0 or has_intro):
                return {
                    "tool": "get_book_summary",
                    "result": res,
                    "found": found or 1,
                }
        return None

    # 3. Quran lookup with structured surah/ayah/query parameters
    if intent == "quran":
        surah = signals.get("quran_surah")
        ayah = signals.get("quran_ayah")
        q_val = signals.get("quran_query")
        q_clean = q_val.strip() if isinstance(q_val, str) else None
        if surah is not None or q_clean:
            try:
                res = await _dispatch_tool_with_retry(
                    "search_quran",
                    {"surah": surah, "ayah": ayah, "q": q_clean},
                    ctx,
                )
            except Exception as exc:
                log_json(
                    logger,
                    logging.WARNING,
                    "Direct search_quran failed; falling back to retrieval agent",
                    error=str(exc),
                )
                return None

            found = int(res.get("found_count", 0) or 0)
            if res.get("ok") and (found > 0 or bool(res.get("surah_metadata"))):
                return {"tool": "search_quran", "result": res, "found": found}
        return None

    # 4. Single-term dictionary lookup
    if intent == "dictionary":
        if signals.get("has_title") or signals.get("has_author"):
            return None
        if effective_q and _BOOK_USAGE_IN_DICT_QUERY_RE.search(effective_q):
            return None

        subtype = signals.get("dictionary_subtype")
        raw_term = signals.get("dictionary_term")
        term = raw_term.strip() if isinstance(raw_term, str) else ""
        if not subtype or subtype not in _DICTIONARY_SUBTYPE_TOOL_MAP:
            return None
        # Proverbs allow an empty term (fetches a random proverb); all other tools need a term
        if not term and subtype != "proverbs":
            return None
        # In Reader mode, "X كىم؟" character questions must search the active book, not history dict
        if subtype == "history_term" and not ctx.is_global and ctx.book_id:
            return None

        tool_name, arg_key = _DICTIONARY_SUBTYPE_TOOL_MAP[subtype]
        try:
            res = await _dispatch_tool_with_retry(tool_name, {arg_key: term}, ctx)
        except Exception as exc:
            log_json(
                logger,
                logging.WARNING,
                "Direct dictionary tool failed; falling back to retrieval agent",
                tool=tool_name,
                error=str(exc),
            )
            return None

        if not res.get("ok"):
            return None

        found = int(res.get("found_count", 0) or 0)
        # Per AGENT_SYSTEM_PROMPT Step 4: zero-hit history_term must fall through
        # to book/KG content search, whereas lexical dictionary lookups are final
        # even on zero results (do not retry alternate spellings or book chunks).
        if subtype == "history_term" and found == 0:
            return None

        return {"tool": tool_name, "result": res, "found": found}

    return None


def select_answer_model(
    chat_model: str,
    fast_model: Optional[str],
    signals: Optional[dict],
    observations: list[dict],
    *,
    tiered_enabled: bool = True,
) -> str:
    """Select the synthesis model for `KitabimAnswerAgent` (Bonus tiered routing).

    When `chat_model` is a higher-tier model (e.g. `gemini-3.7-flash` or
    `gemini-4-hydrogen`) and `fast_model` is a lighter model (e.g.
    `gemini-3.1-flash-lite`), routes structured single-source turns
    (`dictionary`, `quran`, `summary`, `catalog`, `current_page`) that did not
    require multi-chunk passage synthesis to `fast_model`, while keeping all
    literary/historical passage, identity, relationship, and composite synthesis
    on `chat_model`.
    """
    if not tiered_enabled or not fast_model:
        return chat_model
    clean_fast = fast_model.strip()
    if (
        not clean_fast
        or clean_fast == chat_model
        or "embedding" in clean_fast.lower()
        or "tts" in clean_fast.lower()
    ):
        return chat_model

    sig = signals if isinstance(signals, dict) else {}
    if sig.get("is_composite"):
        return chat_model

    has_chunk_obs = any(
        isinstance(obs, dict) and obs.get("tool") in CHUNK_RESULT_TOOLS
        for obs in observations
    )
    if has_chunk_obs:
        return chat_model

    intent = sig.get("intent")
    if intent in _FAST_ANSWER_INTENTS or sig.get("is_current_page_query") is True:
        return clean_fast

    return chat_model
