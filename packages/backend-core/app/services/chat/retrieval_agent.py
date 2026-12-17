"""Retrieval Agent builder using Google ADK"""

from __future__ import annotations

from typing import Optional
from google.adk import Agent
from google.genai import types

from app.llm.models import chat_plumbing_thinking_config
from app.services.rag.agent.prompts import build_agent_system_prompt
from app.services.rag.agent.tools import (
    search_chunks,
    search_keyword_phrase,
    search_books_by_summary,
    find_books_by_title,
    rewrite_query,
    get_book_author,
    get_books_by_author,
    search_catalog,
    get_book_summary,
    get_sister_volumes,
    get_current_page,
    lookup_uyghur_word,
    lookup_history_term,
    translate_english_to_uyghur,
    check_word_spelling,
    lookup_uyghur_name,
    search_language_sources,
    lookup_proverbs,
    lookup_synonyms,
    search_quran,
)

ALL_TOOLS = [
    search_chunks,
    search_keyword_phrase,
    search_books_by_summary,
    find_books_by_title,
    rewrite_query,
    get_book_author,
    get_books_by_author,
    search_catalog,
    get_book_summary,
    get_sister_volumes,
    get_current_page,
    lookup_uyghur_word,
    lookup_history_term,
    translate_english_to_uyghur,
    check_word_spelling,
    lookup_uyghur_name,
    search_language_sources,
    lookup_proverbs,
    lookup_synonyms,
    search_quran,
]

_LEXICAL_DICTIONARY_TOOLS = frozenset(
    {
        lookup_uyghur_word,
        translate_english_to_uyghur,
        check_word_spelling,
        lookup_uyghur_name,
        search_language_sources,
        lookup_proverbs,
        lookup_synonyms,
    }
)
_ALL_DICTIONARY_TOOLS = _LEXICAL_DICTIONARY_TOOLS | {lookup_history_term}
_LEXICAL_SUBTYPES = frozenset(
    {
        "uyghur_definition",
        "english_uyghur",
        "spelling",
        "names",
        "proverbs",
        "synonyms",
        "general",
    }
)


def select_retrieval_tools(
    intent_signals: Optional[dict] = None,
    *,
    summary_narrowing_enabled: bool = True,
    in_reader_page: Optional[bool] = None,
    has_history: Optional[bool] = None,
) -> list:
    """Select the minimal safe tool subset for KitabimRetrievalAgent.

    When `intent_signals` is None and no context flags are passed, returns the
    full toolset (preserving default agent inspection behavior). On live chat
    turns, prunes cross-domain tool schemas (e.g. 8 dictionary tools + Quran on
    book-passage queries, or book/catalog tools on pure lexical/Quran queries)
    to save ~1.5K–2.5K input tokens on every ADK step.
    """
    base = (
        list(ALL_TOOLS)
        if summary_narrowing_enabled
        else [t for t in ALL_TOOLS if t is not search_books_by_summary]
    )

    signals = intent_signals if isinstance(intent_signals, dict) else {}
    drop: set = set()

    if in_reader_page is False and not signals.get("is_current_page_query"):
        drop.add(get_current_page)

    already_rewritten = bool(
        signals.get("needs_rewrite") and signals.get("rewritten_question")
    )
    if has_history is False or already_rewritten:
        drop.add(rewrite_query)

    if (
        signals
        and not signals.get("is_composite")
        and not signals.get("is_current_page_query")
    ):
        intent = signals.get("intent")
        if intent == "quran":
            allowed = {search_quran, rewrite_query} - drop
            return [t for t in base if t in allowed]

        if intent == "dictionary":
            subtype = signals.get("dictionary_subtype")
            if subtype in _LEXICAL_SUBTYPES and not (
                signals.get("has_title") or signals.get("has_author")
            ):
                allowed = (_LEXICAL_DICTIONARY_TOOLS | {rewrite_query}) - drop
                return [t for t in base if t in allowed]
            drop.add(search_quran)

        elif intent == "catalog":
            drop |= _ALL_DICTIONARY_TOOLS | {search_quran}

        elif intent in ("passage", "summary", "relationship", "identity"):
            drop |= _LEXICAL_DICTIONARY_TOOLS | {search_quran}
            # Keep lookup_history_term only for global identity queries ("X كىم؟")
            if intent != "identity" or in_reader_page is True:
                drop.add(lookup_history_term)

    return [t for t in base if t not in drop]


def build_retrieval_agent(
    model: str,
    intent_signals: Optional[dict] = None,
    summary_narrowing_enabled: bool = True,
    *,
    in_reader_page: Optional[bool] = None,
    has_history: Optional[bool] = None,
) -> Agent:
    """Build the Retrieval Agent focused exclusively on tool execution and context gathering.

    The Retrieval Agent uses the retrieval system prompt and tools, stopping once
    evidence is gathered. summary_narrowing_enabled=False (the
    rag_summary_narrowing_enabled system_config) drops the search_books_by_summary
    tool and uses the direct-chunk prompt variant.
    """
    static_instructions = build_agent_system_prompt(
        summary_narrowing=summary_narrowing_enabled
    )
    dynamic_instructions = ""
    if intent_signals:
        hints = []
        if intent_signals.get("intent") and intent_signals["intent"] != "open":
            hints.append(
                f"- Query hint: Primary intent classified as '{intent_signals['intent']}'"
            )
        if intent_signals.get("is_current_page_query"):
            hints.append(
                "- Query hint: User is explicitly asking about the current page — call get_current_page() and STOP."
            )
        if intent_signals.get("is_volume_shift"):
            tv = intent_signals.get("target_volume")
            vol_note = f" (target_volume={tv})" if tv is not None else ""
            hints.append(
                f"- Query hint: User is asking about another volume of the book{vol_note} — call get_sister_volumes first."
            )
        if intent_signals.get("needs_rewrite") and intent_signals.get(
            "rewritten_question"
        ):
            hints.append(
                f"- Query hint: Standalone rewritten question already resolved as '{intent_signals['rewritten_question']}' — do NOT call rewrite_query again; use this standalone phrasing for search tools."
            )
        if intent_signals.get("dictionary_subtype"):
            hints.append(
                f"- Query hint: Dictionary subtype identified as '{intent_signals['dictionary_subtype']}'"
            )
        if intent_signals.get("dictionary_term"):
            hints.append(
                f"- Query hint: Dictionary term already extracted as '{intent_signals['dictionary_term']}' "
                "— pass this exact string as the term argument to whichever dictionary tool you call; "
                "do not re-extract or re-spell it from the raw question."
            )
        if (
            intent_signals.get("quran_surah")
            or intent_signals.get("quran_ayah")
            or intent_signals.get("quran_query")
        ):
            hints.append(
                f"- Query hint: Quran lookup parameters — surah={intent_signals.get('quran_surah')}, "
                f"ayah={intent_signals.get('quran_ayah')}, q={intent_signals.get('quran_query')!r}"
            )
        if intent_signals.get("catalog_subtype"):
            hints.append(
                f"- Query hint: Catalog query subtype identified as '{intent_signals['catalog_subtype']}'"
            )
        pre_matched_ids = list(
            dict.fromkeys(
                str(b["id"])
                for b in [
                    *(intent_signals.get("matched_books") or []),
                    *(intent_signals.get("matched_author_books") or []),
                ]
                if isinstance(b, dict) and b.get("id")
            )
        )
        if pre_matched_ids:
            hints.append(
                f"- Query hint: Book IDs already resolved from the question: {pre_matched_ids[:30]} "
                "— pass these book_ids directly to search_chunks / get_book_summary without re-running find_books_by_title or get_books_by_author."
            )
        if intent_signals.get("is_composite") and isinstance(
            intent_signals.get("sub_questions"), list
        ):
            sub_qs = [
                sq.get("question", "").strip()
                for sq in intent_signals["sub_questions"]
                if isinstance(sq, dict) and sq.get("question")
            ]
            if len(sub_qs) > 1:
                hints.append(
                    "- Query hint: Composite multi-part question — gather evidence covering every sub-question before stopping: "
                    + " ; ".join(f"({i + 1}) {sq}" for i, sq in enumerate(sub_qs))
                )
        if hints:
            dynamic_instructions = (
                "Structured Intent Hints from Query Analysis:\n" + "\n".join(hints)
            )

    tools = select_retrieval_tools(
        intent_signals,
        summary_narrowing_enabled=summary_narrowing_enabled,
        in_reader_page=in_reader_page,
        has_history=has_history,
    )

    thinking_kwargs = chat_plumbing_thinking_config(model)
    gen_config = (
        types.GenerateContentConfig(
            thinking_config=types.ThinkingConfig(**thinking_kwargs)
        )
        if thinking_kwargs
        else None
    )

    # Keep the ~6.6K-token prompt + 20 tool schemas in `static_instruction` so
    # ADK emits an identical system prefix across users and turns (enabling
    # 90%-95% Gemini implicit-cache discounts even on Call 1), while per-turn
    # intent hints go into `instruction` (fenced into contents by ADK).
    agent = Agent(
        model=model,
        name="KitabimRetrievalAgent",
        description="Retrieves evidence from books, Quran, catalog, and dictionaries.",
        static_instruction=static_instructions,
        instruction=dynamic_instructions,
        tools=tools,
        generate_content_config=gen_config,
    )
    return agent
