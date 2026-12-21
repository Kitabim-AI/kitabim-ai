"""LLM-as-judge scoring for RAG chat answer quality (faithfulness/answer_relevance/context_precision)."""

from __future__ import annotations

import json
import logging
import math
import re
from dataclasses import dataclass

from google.genai import types

from app.core.prompts import (
    RAG_DECISION_JUDGE_INPUT_TEMPLATE,
    RAG_DECISION_JUDGE_QUESTIONS,
    RAG_JUDGE_PROMPT,
)
from app.llm.models import (
    build_text_llm,
    chat_plumbing_thinking_config,
    create_decision,
    is_decision_model,
)
from app.utils.observability import log_json

logger = logging.getLogger("app.services.rag.judge")


@dataclass(frozen=True)
class JudgeScores:
    faithfulness: float
    answer_relevance: float
    context_precision: float


_XML_DELIMITER_TAG_RE = re.compile(
    r"<(/?)(question|context|answer|candidates)\b",
    re.IGNORECASE,
)


def _escape_xml_delimiters(text: str) -> str:
    """Neutralize XML prompt delimiter tags case-insensitively inside untrusted text."""
    return _XML_DELIMITER_TAG_RE.sub(lambda m: f"&lt;{m.group(1)}{m.group(2)}", text)


def _clamp(value: float) -> float:
    if not math.isfinite(value):
        raise ValueError(f"Non-finite judge score: {value!r}")
    return max(0.0, min(1.0, value))


async def _score_answer_decision(
    safe_q: str,
    safe_c: str,
    safe_a: str,
    model: str,
    usage_out: dict | None = None,
) -> JudgeScores:
    """Score faithfulness, answer_relevance, and context_precision via `gemini-decision-2`."""
    input_text = RAG_DECISION_JUDGE_INPUT_TEMPLATE.format(
        question=safe_q, context=safe_c, answer=safe_a
    )
    resp = await create_decision(
        input_text,
        RAG_DECISION_JUDGE_QUESTIONS,
        model_name=model,
        stage="judge",
        usage_out=usage_out,
    )
    answers = resp.get("answers")
    if not isinstance(answers, dict):
        raise ValueError(f"Judge decision response missing answers dict: {resp!r}")

    normalized: dict[str, float] = {}
    for key, q_spec in RAG_DECISION_JUDGE_QUESTIONS.items():
        ans = answers.get(key)
        raw_val = ans.get("score") if isinstance(ans, dict) else None
        if not isinstance(raw_val, (int, float)) or isinstance(raw_val, bool):
            raise ValueError(
                f"Judge response missing/invalid score fields for {key}: {answers!r}"
            )
        float_val = float(raw_val)
        if not math.isfinite(float_val):
            raise ValueError(
                f"Judge response returned non-finite score for {key}: {raw_val!r}"
            )
        max_level = max(1, len(q_spec["criteria"]) - 1)
        normalized[key] = round(_clamp(float_val / float(max_level)), 4)

    return JudgeScores(
        faithfulness=normalized["faithfulness"],
        answer_relevance=normalized["answer_relevance"],
        context_precision=normalized["context_precision"],
    )


async def score_answer(
    question: str,
    answer: str,
    context: str,
    model: str,
    usage_out: dict | None = None,
) -> JudgeScores:
    """Score a RAG chat turn on faithfulness, answer_relevance, and context_precision
    with a single combined LLM-judge call. Raises on malformed/missing judge output —
    callers are expected to treat that as a scoring failure, not silently default.

    This runs in the worker, outside any live chat turn's QueryContext, so
    usage isn't auto-attributed via the ContextVar the way it is for the
    reranker/agents — pass a dict via usage_out to read the token counts
    back (see rag_eval_job, which uses this to backfill judge_cost_usd)."""
    safe_q = _escape_xml_delimiters(question or "")
    safe_c = _escape_xml_delimiters(context or "")
    safe_a = _escape_xml_delimiters(answer or "")

    if is_decision_model(model):
        scores = await _score_answer_decision(
            safe_q, safe_c, safe_a, model, usage_out=usage_out
        )
        log_json(
            logger,
            logging.INFO,
            "RAG judge scored answer",
            model=model,
            faithfulness=scores.faithfulness,
            answer_relevance=scores.answer_relevance,
            context_precision=scores.context_precision,
        )
        return scores

    prompt = RAG_JUDGE_PROMPT.format(question=safe_q, context=safe_c, answer=safe_a)

    llm = build_text_llm(model)
    thinking_kwargs = chat_plumbing_thinking_config(model)
    res_text = await llm.ainvoke(
        prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            thinking_config=(
                types.ThinkingConfig(**thinking_kwargs) if thinking_kwargs else None
            ),
        ),
        stage="judge",
        usage_out=usage_out,
    )

    match = re.search(r"\{.*\}", res_text, re.DOTALL)
    if not match:
        raise ValueError(f"Judge response contained no JSON object: {res_text!r}")

    data = json.loads(match.group())

    try:
        scores = JudgeScores(
            faithfulness=_clamp(float(data["faithfulness"])),
            answer_relevance=_clamp(float(data["answer_relevance"])),
            context_precision=_clamp(float(data["context_precision"])),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(
            f"Judge response missing/invalid score fields: {data!r}"
        ) from exc

    log_json(
        logger,
        logging.INFO,
        "RAG judge scored answer",
        faithfulness=scores.faithfulness,
        answer_relevance=scores.answer_relevance,
        context_precision=scores.context_precision,
    )
    return scores
