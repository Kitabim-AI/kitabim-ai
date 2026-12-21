"""LLM-based reranker replacing _grade_context's relative-score selection with
real semantic reranking. _grade_context itself is untouched and remains the
fallback path when the reranker call fails, times out, or returns malformed
output — see the retrieval design spec for the error-handling rationale."""

from __future__ import annotations

import json
import logging
import math
import re

from google.genai import types

from app.core.prompts import (
    RAG_DECISION_RERANK_CRITERIA,
    RAG_DECISION_RERANK_INPUT_TEMPLATE,
    RAG_RERANK_PROMPT,
)
from app.llm.models import (
    build_text_llm,
    chat_plumbing_thinking_config,
    create_decision,
    is_decision_model,
)
from app.services.rag.agent.config import (
    AGENT_MAX_CONTEXT_CHUNKS,
    CHUNK_RESULT_TOOLS,
    MIN_CHUNKS_AFTER_GRADING,
    RERANK_MAX_CANDIDATE_CHARS,
    RERANK_MAX_INPUT_CHUNKS,
)
from app.services.rag.answer_builder import Document, format_document
from app.utils.observability import log_json

logger = logging.getLogger("app.services.rag.agent.reranker")

_NO_DOCS_MESSAGE = "NO RELEVANT DOCUMENTS FOUND IN THE LIBRARY."
_XML_DELIMITER_TAG_RE = re.compile(
    r"<(/?)(question|candidates|context|answer)\b",
    re.IGNORECASE,
)


def _escape_xml_delimiters(text: str) -> str:
    """Neutralize XML prompt delimiter tags case-insensitively inside untrusted text."""
    return _XML_DELIMITER_TAG_RE.sub(lambda m: f"&lt;{m.group(1)}{m.group(2)}", text)


# Expected score threshold on the 3-level [0, 1, 2] rubric: keeps passages with
# genuine partial/indirect evidence (>= 0.50) and direct answers (~1.5-2.0) while
# filtering off-topic noise (~0.0-0.3).
DECISION_RERANK_MIN_SCORE = 0.50


def is_better_duplicate(new_meta: dict, old_meta: dict) -> bool:
    """For two hits on the same (book_id, page), True when the new one should
    replace the old. A keyword hit (has `rank`) beats a vector chunk: it
    carries the whole page text, which contains the chunk, plus the exact
    phrase the agent searched for. Between two hits of the same kind, the
    higher score wins (rank for keyword hits, (rrf_score, score) otherwise).
    """
    new_kw = new_meta.get("rank") is not None
    old_kw = old_meta.get("rank") is not None
    if new_kw != old_kw:
        return new_kw
    if new_kw:
        return (new_meta.get("rank") or 0.0) > (old_meta.get("rank") or 0.0)
    return (new_meta.get("rrf_score", 0.0), new_meta.get("score", 0.0)) > (
        old_meta.get("rrf_score", 0.0),
        old_meta.get("score", 0.0),
    )


def _pool_and_dedup(observations: list[dict]) -> tuple[list[Document], int]:
    """Pool chunks from every search_chunks/search_keyword_phrase observation,
    deduping identical chunks by `(book_id, page, section_id, chunk_index)` and
    dropping single-page vector chunks when a full-page keyword hit already
    covers `(book_id, page)`."""
    docs: list[Document] = []
    total_raw_chunks = 0
    seen: dict[tuple, int] = {}
    keyword_pages: dict[tuple, int] = {}

    for obs in observations:
        if obs.get("tool") not in CHUNK_RESULT_TOOLS:
            continue

        res = obs.get("result", {})
        if not res.get("ok", False):
            continue
        data = res.get("data") or res
        if not isinstance(data, dict):
            continue
        chunks = data.get("chunks", [])
        if not chunks:
            continue
        total_raw_chunks += len(chunks)
        for c in chunks:
            page_val = (
                c.get("page") if c.get("page") is not None else c.get("page_number")
            )
            is_kw_page = c.get("rank") is not None and c.get("chunk_index") is None
            doc = Document(
                page_content=c.get("text", ""),
                metadata={
                    "title": c.get("title") or "Unknown",
                    "author": c.get("author") or None,
                    "volume": c.get("volume"),
                    "page": page_val,
                    "page_number": page_val,
                    "chunk_index": c.get("chunk_index"),
                    "end_page_number": c.get("end_page_number"),
                    "section_id": c.get("section_id"),
                    "section_title": c.get("section_title"),
                    "content_page_number": c.get("content_page_number"),
                    "end_content_page_number": c.get("end_content_page_number"),
                    "book_id": c.get("book_id"),
                    "score": c.get("score", 0.0),
                    "rrf_score": c.get("rrf_score", 0.0),
                    "rank": c.get("rank"),
                    "surah_name_en": c.get("surah_name_en"),
                    "surah": c.get("surah"),
                    "ayah": c.get("ayah"),
                },
            )
            if is_kw_page:
                kw_key = (c.get("book_id"), page_val)
                if kw_key in keyword_pages:
                    existing_idx = keyword_pages[kw_key]
                    if is_better_duplicate(doc.metadata, docs[existing_idx].metadata):
                        docs[existing_idx] = doc
                    continue
                idx_pos = len(docs)
                keyword_pages[kw_key] = idx_pos
                docs.append(doc)
                continue

            key = (
                c.get("book_id"),
                page_val,
                c.get("section_id"),
                c.get("chunk_index"),
            )
            if key in seen:
                if is_better_duplicate(doc.metadata, docs[seen[key]].metadata):
                    docs[seen[key]] = doc
                continue
            seen[key] = len(docs)
            docs.append(doc)

    if keyword_pages:
        docs = [
            d
            for d in docs
            if d.metadata.get("rank") is not None
            or (d.metadata.get("book_id"), d.metadata.get("page")) not in keyword_pages
            or (
                d.metadata.get("end_page_number") is not None
                and d.metadata.get("page") is not None
                and int(d.metadata["end_page_number"]) > int(d.metadata["page"])
            )
        ]
    return docs, total_raw_chunks


def _metadata_parts(observations: list[dict]) -> list[str]:
    parts = []
    for obs in observations:
        res = obs.get("result", {})
        if not res.get("ok", False):
            continue
        data = res.get("data") or res
        if isinstance(data, dict) and data.get("context"):
            parts.append(data["context"])
    return parts


def _join_context(metadata_parts: list[str], chunk_parts: list[str]) -> str:
    all_parts = metadata_parts + chunk_parts
    return "\n\n---\n\n".join(all_parts) if all_parts else _NO_DOCS_MESSAGE


def _format_rerank_candidate(doc: Document) -> str:
    """Format a candidate Document for the reranker prompt with a bounded body
    preview so multi-thousand-char chunks/pages don't bloat reranker input tokens.
    The original Document in `candidates` stays untouched for AnswerAgent."""
    content = doc.page_content or ""
    if RERANK_MAX_CANDIDATE_CHARS > 0 and len(content) > RERANK_MAX_CANDIDATE_CHARS:
        trimmed = Document(
            page_content=content[:RERANK_MAX_CANDIDATE_CHARS].rstrip() + "…",
            metadata=doc.metadata,
        )
        return format_document(trimmed)
    return format_document(doc)


async def _rerank_documents_decision(
    safe_q: str,
    safe_cands: str,
    capped: list[Document],
    model: str,
    limit: int,
) -> list[Document]:
    """Score and order `capped` in a single forward pass via `gemini-decision-2`."""
    input_text = RAG_DECISION_RERANK_INPUT_TEMPLATE.format(
        question=safe_q, candidates=safe_cands
    )
    questions = {
        f"c_{i}": {
            "type": "score",
            "instructions": (
                f"Rate how relevant candidate passage [{i}] inside <candidates> "
                "is for answering <question>."
            ),
            "criteria": RAG_DECISION_RERANK_CRITERIA,
        }
        for i in range(1, len(capped) + 1)
    }
    resp = await create_decision(
        input_text,
        questions,
        model_name=model,
        stage="reranker",
    )
    answers = resp.get("answers")
    if not isinstance(answers, dict):
        raise ValueError(f"Decision reranker returned no answers dict: {resp!r}")

    scored: list[tuple[float, int, Document]] = []
    scores_by_id: dict[int, float] = {}
    for i, doc in enumerate(capped, start=1):
        ans = answers.get(f"c_{i}")
        if (
            not isinstance(ans, dict)
            or not isinstance(ans.get("score"), (int, float))
            or isinstance(ans.get("score"), bool)
        ):
            raise ValueError(
                f"Decision reranker missing numeric score for c_{i}: {ans!r}"
            )
        val = float(ans["score"])
        if not math.isfinite(val):
            raise ValueError(
                f"Decision reranker returned non-finite score for c_{i}: {ans!r}"
            )
        scores_by_id[id(doc)] = val
        if val >= DECISION_RERANK_MIN_SCORE:
            scored.append((val, i, doc))

    scored.sort(
        key=lambda item: (
            item[0],
            item[2].metadata.get("rrf_score", 0.0),
            item[2].metadata.get("score", 0.0),
            -item[1],
        ),
        reverse=True,
    )
    ordered_docs = [doc for _, _, doc in scored]

    if not ordered_docs and capped:
        for d in sorted(
            capped,
            key=lambda d: (
                scores_by_id.get(id(d), 0.0),
                d.metadata.get("rrf_score", 0.0),
                d.metadata.get("score", 0.0),
            ),
            reverse=True,
        )[:MIN_CHUNKS_AFTER_GRADING]:
            ordered_docs.append(d)

    return ordered_docs[:limit]


async def rerank_documents(
    question: str,
    candidates: list[Document],
    model: str,
    max_chunks: int | None = None,
) -> list[Document]:
    """Run the LLM reranker over `candidates` (`<= RERANK_MAX_INPUT_CHUNKS`) and return
    the selected `Document` subset in reranked relevance order."""
    if not candidates:
        return []

    capped = candidates[:RERANK_MAX_INPUT_CHUNKS]
    numbered = "\n\n".join(
        f"[{i}] {_format_rerank_candidate(d)}" for i, d in enumerate(capped, start=1)
    )
    safe_q = _escape_xml_delimiters(question or "")
    safe_cands = _escape_xml_delimiters(numbered)
    limit = max_chunks if max_chunks is not None else AGENT_MAX_CONTEXT_CHUNKS

    if is_decision_model(model):
        return await _rerank_documents_decision(
            safe_q, safe_cands, capped, model, limit
        )

    prompt = RAG_RERANK_PROMPT.format(question=safe_q, candidates=safe_cands)

    llm = build_text_llm(model)
    thinking_kwargs = chat_plumbing_thinking_config(model)
    res_text = await llm.ainvoke(
        prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=list[int],
            thinking_config=(
                types.ThinkingConfig(**thinking_kwargs) if thinking_kwargs else None
            ),
        ),
        stage="reranker",
    )

    start = res_text.find("[")
    if start == -1:
        raise ValueError(f"Reranker response contained no JSON array: {res_text!r}")

    # raw_decode parses just the first complete JSON value starting at `start`
    # and ignores anything after it — unlike a greedy bracket regex, this
    # can't be tricked into over-capturing when the model appends trailing
    # commentary (violating the "JSON only" instruction) that happens to
    # contain another '[' or ']' further along in the text.
    try:
        indices, _ = json.JSONDecoder().raw_decode(res_text, start)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Reranker response was not valid JSON: {res_text!r}") from exc

    if not isinstance(indices, list):
        raise ValueError(f"Reranker response was not a JSON list: {indices!r}")

    ordered_docs: list[Document] = []
    seen_idx: set[int] = set()
    for idx in indices:
        # response_schema constrains the model to a JSON integer array, but
        # numeric strings (e.g. "26") have been observed in production
        # despite that — coerce unambiguous numeric strings before validating range.
        if isinstance(idx, str) and idx.strip().lstrip("-").isdigit():
            idx = int(idx)
        if not isinstance(idx, int) or not (1 <= idx <= len(capped)):
            raise ValueError(f"Reranker returned an out-of-range index: {idx!r}")
        if idx in seen_idx:
            continue
        seen_idx.add(idx)
        ordered_docs.append(capped[idx - 1])

    if not ordered_docs and capped:
        # Mirrors _grade_context's existing floor (llm_routed_handler.py), but
        # only triggers on a total rejection (0 of N judged relevant) — a
        # partial, reasoned selection (e.g. 2 of 3) is exactly the filtering
        # the reranker exists to do and must not be padded back out. Library
        # content often requires synthesis rather than a verbatim answer, and
        # a strict "none relevant" LLM verdict shouldn't unilaterally veto
        # everything the answer-generation LLM could still use — fill up to
        # the floor with the next-best original-score candidates instead.
        for d in sorted(
            capped,
            key=lambda d: (
                d.metadata.get("rrf_score", 0.0),
                d.metadata.get("score", 0.0),
            ),
            reverse=True,
        )[:MIN_CHUNKS_AFTER_GRADING]:
            ordered_docs.append(d)

    limit = max_chunks if max_chunks is not None else AGENT_MAX_CONTEXT_CHUNKS
    return ordered_docs[:limit]


async def rerank_context(
    question: str,
    observations: list[dict],
    model: str,
    max_chunks: int | None = None,
) -> tuple[str, int, int]:
    """Drop-in replacement for _grade_context(observations) — same
    (graded_context, before_count, after_count) return shape. Raises on any
    judge failure (call error, timeout, malformed/out-of-range response);
    callers must catch and fall back to _grade_context."""
    docs, total_raw_chunks = _pool_and_dedup(observations)
    metadata_parts = _metadata_parts(observations)

    if not docs:
        return _join_context(metadata_parts, []), total_raw_chunks, 0

    if len(docs) == 1:
        # With a single candidate and MIN_CHUNKS_AFTER_GRADING >= 1, every valid
        # LLM response ([1] or []) yields that same candidate — skip the extra
        # Gemini round-trip.
        return (
            _join_context(metadata_parts, [format_document(docs[0])]),
            total_raw_chunks,
            1,
        )

    candidates = docs
    if len(candidates) > RERANK_MAX_INPUT_CHUNKS:
        # Keyword hits carry `rank`, not a cosine `score`, so a score sort would
        # always push them below every vector hit and cut them. Reserve their
        # slots first, fill the rest with the best-scoring vector hits, and keep
        # the original pool order for the reranker prompt.
        keyword_docs = [d for d in candidates if d.metadata.get("rank") is not None]
        keyword_docs = keyword_docs[:RERANK_MAX_INPUT_CHUNKS]
        other_docs = sorted(
            (d for d in candidates if d.metadata.get("rank") is None),
            key=lambda d: (
                d.metadata.get("rrf_score", 0.0),
                d.metadata.get("score", 0.0),
            ),
            reverse=True,
        )[: RERANK_MAX_INPUT_CHUNKS - len(keyword_docs)]
        keep = {id(d) for d in keyword_docs} | {id(d) for d in other_docs}
        candidates = [d for d in candidates if id(d) in keep]

    graded = await rerank_documents(question, candidates, model, max_chunks=max_chunks)

    log_json(
        logger,
        logging.INFO,
        "Context reranked",
        before=total_raw_chunks,
        after=len(graded),
    )
    chunk_parts = [format_document(d) for d in graded]
    return _join_context(metadata_parts, chunk_parts), total_raw_chunks, len(graded)
