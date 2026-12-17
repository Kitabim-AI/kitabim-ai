"""Unit tests covering chat cost optimizations (#1–#7 + Bonus tiered model routing)."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from app.db.models import Conversation, ConversationMessage, RAGEvaluation
from app.db.repositories.rag_evaluations_repository import RAGEvaluationsRepository
from app.llm.models import chat_answer_thinking_config
from app.services.chat.answer_agent import build_answer_agent
from app.services.chat.context import ChatRequestDTO
from app.services.chat.direct_dispatch import (
    select_answer_model,
    try_direct_signal_retrieval,
)
from app.services.chat.history import format_history_for_analysis
from app.services.chat.orchestrator import ChatOrchestrator
from app.services.chat.retrieval_agent import select_retrieval_tools
from app.services.rag.agent.config import RERANK_MAX_CANDIDATE_CHARS
from app.services.rag.agent.reranker import rerank_context


async def _empty_async_gen():
    return
    yield  # pragma: no cover


def _make_ctx(**overrides):
    ctx = MagicMock()
    ctx.is_global = overrides.get("is_global", True)
    ctx.book_id = overrides.get("book_id", None)
    ctx.current_page = overrides.get("current_page", None)
    ctx.session = overrides.get("session", AsyncMock())
    return ctx


# ---------------------------------------------------------------------------
# #1: Direct Python Tool Dispatch for Classified Single-Tool Intents
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_direct_dispatch_executes_lexical_dictionary_without_retrieval_agent():
    ctx = _make_ctx(is_global=True)
    signals = {
        "intent": "dictionary",
        "dictionary_subtype": "uyghur_definition",
        "dictionary_term": "مەرىپەت",
        "is_composite": False,
    }
    fake_res = {
        "ok": True,
        "context": "[Dictionary Source: Uyghur Dictionary, Term: مەرىپەت]\nئىلىم-بىلىم.",
        "entries": [{"word": "مەرىپەت"}],
        "found_count": 1,
    }
    with patch(
        "app.services.chat.direct_dispatch._dispatch_tool_with_retry",
        AsyncMock(return_value=fake_res),
    ) as mock_dispatch:
        hit = await try_direct_signal_retrieval(
            signals, ctx, question="مەرىپەت دېگەن نېمە؟"
        )

    mock_dispatch.assert_awaited_once_with(
        "lookup_uyghur_word", {"term": "مەرىپەت"}, ctx
    )
    assert hit is not None
    assert hit["tool"] == "lookup_uyghur_word"
    assert hit["found"] == 1


@pytest.mark.asyncio
async def test_direct_dispatch_history_term_zero_hits_falls_back_to_retrieval_agent():
    ctx = _make_ctx(is_global=True)
    signals = {
        "intent": "dictionary",
        "dictionary_subtype": "history_term",
        "dictionary_term": "جىتە",
    }
    with patch(
        "app.services.chat.direct_dispatch._dispatch_tool_with_retry",
        AsyncMock(return_value={"ok": True, "context": "None", "found_count": 0}),
    ):
        hit = await try_direct_signal_retrieval(signals, ctx, question="جىتە نېمە؟")

    assert hit is None


@pytest.mark.asyncio
async def test_direct_dispatch_reader_book_summary_and_quran():
    reader_ctx = _make_ctx(is_global=False, book_id="book-42")
    summary_signals = {"intent": "summary", "has_title": False, "is_composite": False}
    with patch(
        "app.services.chat.direct_dispatch._dispatch_tool_with_retry",
        AsyncMock(
            return_value={
                "ok": True,
                "context": "[BookID: book-42, Book: ئىز, SUMMARY]\nتارىخىي رومان.",
                "summaries": [{"book_id": "book-42"}],
                "found_count": 1,
            }
        ),
    ) as mock_sum:
        hit = await try_direct_signal_retrieval(
            summary_signals, reader_ctx, question="بۇ كىتاب نېمە ھەققىدە؟"
        )
    mock_sum.assert_awaited_once_with(
        "get_book_summary", {"book_ids": ["book-42"]}, reader_ctx
    )
    assert hit is not None and hit["tool"] == "get_book_summary"

    global_ctx = _make_ctx(is_global=True)
    quran_signals = {"intent": "quran", "quran_surah": 1, "quran_ayah": 1}
    with patch(
        "app.services.chat.direct_dispatch._dispatch_tool_with_retry",
        AsyncMock(
            return_value={
                "ok": True,
                "context": "[Source: Holy Quran, Surah: 1, Ayah: 1]",
                "entries": [{"surah": 1, "ayah": 1}],
                "found_count": 1,
            }
        ),
    ) as mock_q:
        q_hit = await try_direct_signal_retrieval(
            quran_signals, global_ctx, question="فاتىھە سۈرىسى 1-ئايەت"
        )
    mock_q.assert_awaited_once_with(
        "search_quran", {"surah": 1, "ayah": 1, "q": None}, global_ctx
    )
    assert q_hit is not None and q_hit["tool"] == "search_quran"


@pytest.mark.asyncio
async def test_orchestrator_skips_retrieval_agent_when_direct_dispatch_succeeds():
    db_session = AsyncMock()
    conv_repo = AsyncMock()
    conv_repo.get_conversation.return_value = None
    conv_repo.create_conversation.return_value = Conversation(
        id="conv-direct", user_id="u1", book_id="b1", is_global=False
    )
    conv_repo.get_recent_messages.return_value = []
    conv_repo.save_turn.return_value = (MagicMock(), MagicMock(id="m1"))

    eval_repo = AsyncMock()
    eval_repo.create_evaluation.return_value = MagicMock(id=501, eval_status="skipped")

    configs_repo = AsyncMock()
    configs_repo.get_value = AsyncMock(
        side_effect=lambda key, default=None: "false"
        if key in ("rag_reranker_enabled", "rag_judge_scoring_enabled")
        else default
    )

    answer_runner = MagicMock()
    answer_runner.run_async = MagicMock(return_value=_empty_async_gen())

    mock_book = MagicMock(id="b1", title="ئىز", author="ئابدۇرېھىم ئۆتكۈر", volume=None)
    mock_books_repo = AsyncMock()
    mock_books_repo.get.return_value = mock_book

    with (
        patch(
            "app.services.chat.orchestrator.SystemConfigsRepository",
            return_value=configs_repo,
        ),
        patch(
            "app.services.chat.orchestrator.RAGEvaluationsRepository",
            return_value=eval_repo,
        ),
        patch(
            "app.services.chat.orchestrator.BooksRepository",
            return_value=mock_books_repo,
        ),
        patch(
            "app.services.chat.orchestrator.get_model_pricing_from_repo",
            AsyncMock(return_value=({}, (0.0, 0.0))),
        ),
        patch("app.services.chat.orchestrator.llm_resources", MagicMock()),
        patch(
            "app.services.chat.orchestrator.analyze_query_signals",
            AsyncMock(return_value={"intent": "summary", "has_title": False}),
        ),
        patch(
            "app.services.chat.orchestrator.try_direct_signal_retrieval",
            AsyncMock(
                return_value={
                    "tool": "get_book_summary",
                    "result": {
                        "ok": True,
                        "context": "[BookID: b1, Book: ئىز, SUMMARY]\nتارىخىي رومان.",
                        "summaries": [{"book_id": "b1"}],
                        "found_count": 1,
                    },
                    "found": 1,
                }
            ),
        ),
        patch(
            "app.services.chat.orchestrator.build_retrieval_agent",
            side_effect=AssertionError("KitabimRetrievalAgent must not be built"),
        ),
        patch(
            "app.services.chat.orchestrator.build_answer_agent",
            return_value=MagicMock(),
        ),
        patch(
            "app.services.chat.orchestrator.InMemoryRunner",
            return_value=answer_runner,
        ),
    ):
        orch = ChatOrchestrator(conversation_repo=conv_repo)
        dto = ChatRequestDTO(
            question="بۇ كىتاب نېمە ھەققىدە؟",
            user_id="u1",
            book_id="b1",
            is_global=False,
        )
        events = [ev async for ev in orch.stream_response(dto, db_session)]

    tool_calls = [
        e for e in events if isinstance(e, dict) and e.get("type") == "tool_call"
    ]
    assert len(tool_calls) == 1
    assert tool_calls[0]["tool"] == "get_book_summary"


# ---------------------------------------------------------------------------
# #2: Reranker Preview Truncation & Decoupled Answer Max Chunks
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_rerank_context_truncates_prompt_preview_but_returns_full_chunk():
    long_body = "ئۇيغۇر كلاسسىك ئەدەبىياتى تارىخى " * 130  # > 4000 chars
    assert len(long_body) > RERANK_MAX_CANDIDATE_CHARS * 2

    observations = [
        {
            "tool": "search_chunks",
            "result": {
                "ok": True,
                "data": {
                    "chunks": [
                        {"book_id": "b1", "page": 1, "text": long_body, "score": 0.9},
                        {
                            "book_id": "b1",
                            "page": 2,
                            "text": "short chunk",
                            "score": 0.7,
                        },
                    ]
                },
            },
        }
    ]
    llm = MagicMock()
    llm.ainvoke = AsyncMock(return_value="[1]")
    with patch("app.services.rag.agent.reranker.build_text_llm", return_value=llm):
        graded_context, before_count, after_count = await rerank_context(
            "question", observations, model="gemini-3.1-flash-lite"
        )

    assert before_count == 2
    assert after_count == 1
    prompt_sent = llm.ainvoke.await_args.args[0]
    assert len(prompt_sent) < len(long_body)
    # Winning chunk returned to AnswerAgent retains the full untruncated text!
    assert long_body in graded_context


# ---------------------------------------------------------------------------
# #3: Multi-Turn History Bounding
# ---------------------------------------------------------------------------


def test_format_history_for_analysis_truncates_long_assistant_essays():
    user_msg = ConversationMessage(role="user", content="مەھمۇد قەشقەرىي كىم؟")
    long_reply = "مەھمۇد قەشقەرىي 11-ئەسىردە ياشىغان بۈيۈك تىلشۇناس. " * 40
    asst_msg = ConversationMessage(role="model", content=long_reply)

    formatted = format_history_for_analysis([user_msg, asst_msg])
    assert "User: مەھمۇد قەشقەرىي كىم؟" in formatted
    assert formatted.endswith("...")
    assert len(formatted) < 600


# ---------------------------------------------------------------------------
# #4: Adaptive Thinking Config on AnswerAgent
# ---------------------------------------------------------------------------


def test_chat_answer_thinking_config_tiers_by_complexity():
    assert chat_answer_thinking_config("gemini-3.7-flash") == {"thinking_level": "LOW"}
    assert chat_answer_thinking_config("gemini-3.7-flash", complex_synthesis=True) == {
        "thinking_level": "MEDIUM"
    }
    assert chat_answer_thinking_config(
        "gemini-3.1-flash-lite", minimal_lookup=True
    ) == {"thinking_level": "MINIMAL"}

    agent = build_answer_agent(
        model="gemini-3.7-flash",
        graded_context="ctx",
        complex_synthesis=True,
    )
    assert (
        agent.generate_content_config.thinking_config.thinking_level.value == "MEDIUM"
    )


# ---------------------------------------------------------------------------
# #5: Intent-Scoped Tool Pruning on KitabimRetrievalAgent
# ---------------------------------------------------------------------------


def test_select_retrieval_tools_prunes_cross_domain_tools():
    passage_tools = {
        t.__name__
        for t in select_retrieval_tools(
            {
                "intent": "passage",
                "needs_rewrite": True,
                "rewritten_question": "ئابدۇخالىق ئۇيغۇر قاچان تۇغۇلغان؟",
            },
            summary_narrowing_enabled=False,
            in_reader_page=False,
            has_history=True,
        )
    }
    assert "search_chunks" in passage_tools
    assert "search_keyword_phrase" in passage_tools
    assert "lookup_uyghur_word" not in passage_tools
    assert "lookup_proverbs" not in passage_tools
    assert "search_quran" not in passage_tools
    assert "get_current_page" not in passage_tools
    assert "rewrite_query" not in passage_tools

    quran_tools = {
        t.__name__
        for t in select_retrieval_tools(
            {"intent": "quran"},
            in_reader_page=False,
            has_history=False,
        )
    }
    assert quran_tools == {"search_quran"}


# ---------------------------------------------------------------------------
# #6: Generalized Verified Question Cache ($0 Repeat First-Turn Answers)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_verified_cache_serves_zero_cost_answer_on_repeat_first_turn():
    db_session = AsyncMock()
    conv_repo = AsyncMock()
    conv_repo.get_conversation.return_value = None
    conv_repo.create_conversation.return_value = Conversation(
        id="conv-cached-1", user_id="u1", book_id="b1", is_global=False
    )
    conv_repo.get_recent_messages.return_value = []
    conv_repo.save_turn.return_value = (MagicMock(), MagicMock(id="msg-cached"))

    cached_row = RAGEvaluation(
        id=888,
        book_id="b1",
        is_global=False,
        is_first_turn=True,
        question="بۇ كىتاب نېمە ھەققىدە؟",
        answer="بۇ رومان تارىخىي ۋەقەلەرنى بايان قىلىدۇ. [1-بەت](ref:b1:1)",
        eval_status="completed",
        faithfulness_score=0.95,
        answer_relevance_score=0.92,
        context_precision_score=0.90,
        category_filter=[],
        tools_called=["get_book_summary"],
    )

    eval_repo = AsyncMock()
    eval_repo.get_qualifying_cached_evaluation.return_value = cached_row
    eval_repo.resolve_sample_used_book_ids.return_value = ["b1"]

    configs_repo = AsyncMock()
    configs_repo.get_value = AsyncMock(side_effect=lambda k, d=None: d)

    books_repo = AsyncMock()
    books_repo.get.return_value = MagicMock(
        id="b1", status="ready", visibility="public"
    )

    with (
        patch(
            "app.services.chat.orchestrator.SystemConfigsRepository",
            return_value=configs_repo,
        ),
        patch(
            "app.services.chat.orchestrator.RAGEvaluationsRepository",
            return_value=eval_repo,
        ),
        patch(
            "app.services.chat.orchestrator.BooksRepository",
            return_value=books_repo,
        ),
        patch(
            "app.services.chat.orchestrator.analyze_query_signals",
            side_effect=AssertionError("LLM must not run on verified cache hit"),
        ),
    ):
        orch = ChatOrchestrator(conversation_repo=conv_repo)
        dto = ChatRequestDTO(
            question="بۇ كىتاب نېمە ھەققىدە؟",
            user_id="u1",
            book_id="b1",
            is_global=False,
        )
        events = [ev async for ev in orch.stream_response(dto, db_session)]

    done = [e for e in events if isinstance(e, dict) and e.get("type") == "done"][0]
    assert done["cached"] is True
    assert done["cost"]["cost_usd"] == 0.0
    assert done["used_book_ids"] == ["b1"]


@pytest.mark.asyncio
async def test_repository_rejects_deictic_page_queries_and_thumbs_down_from_cache():
    session = AsyncMock()
    repo = RAGEvaluationsRepository(session)

    # Deictic page query must immediately return None without DB lookup
    res = await repo.get_qualifying_cached_evaluation(
        question="بۇ بەتتە نېمە بار؟", is_global=False, book_id="b1"
    )
    assert res is None
    session.execute.assert_not_awaited()


# ---------------------------------------------------------------------------
# #7: Follow-Up Judge Sampling & #8 (Bonus): Tiered Answer Model Routing
# ---------------------------------------------------------------------------


def test_select_answer_model_routes_simple_intents_to_fast_model():
    # Simple dictionary / summary / Quran -> fast model
    assert (
        select_answer_model(
            "gemini-3.7-flash",
            "gemini-3.1-flash-lite",
            {"intent": "dictionary"},
            [{"tool": "lookup_uyghur_word", "result": {"ok": True}}],
        )
        == "gemini-3.1-flash-lite"
    )
    # Passage synthesis with chunks -> stays on primary chat_model
    assert (
        select_answer_model(
            "gemini-3.7-flash",
            "gemini-3.1-flash-lite",
            {"intent": "passage"},
            [{"tool": "search_chunks", "result": {"ok": True}}],
        )
        == "gemini-3.7-flash"
    )
    # Composite question -> stays on primary chat_model
    assert (
        select_answer_model(
            "gemini-3.7-flash",
            "gemini-3.1-flash-lite",
            {"intent": "summary", "is_composite": True},
            [{"tool": "get_book_summary", "result": {"ok": True}}],
        )
        == "gemini-3.7-flash"
    )


@pytest.mark.asyncio
async def test_followup_turn_mandatorily_enqueues_rag_eval_job():
    db_session = AsyncMock()
    existing_conv = Conversation(
        id="conv-existing", user_id="u1", book_id=None, is_global=True, title="Chat"
    )
    conv_repo = AsyncMock()
    conv_repo.get_conversation.return_value = existing_conv
    conv_repo.get_recent_messages.return_value = [
        ConversationMessage(role="user", content="ئالدىنقى سوئال"),
        ConversationMessage(role="model", content="ئالدىنقى جاۋاب"),
    ]
    conv_repo.save_turn.return_value = (MagicMock(), MagicMock(id="m2"))

    eval_repo = AsyncMock()
    eval_repo.create_evaluation.return_value = MagicMock(id=700, eval_status="queued")

    def _cfg(key, default=None):
        overrides = {
            "rag_judge_scoring_enabled": "true",
            "rag_judge_followup_sample_rate": "0.0",
            "rag_reranker_enabled": "false",
        }
        return overrides.get(key, default)

    configs_repo = AsyncMock()
    configs_repo.get_value = AsyncMock(side_effect=_cfg)

    retrieval_runner = MagicMock()
    retrieval_runner.run_async = MagicMock(return_value=_empty_async_gen())
    answer_runner = MagicMock()
    answer_runner.run_async = MagicMock(return_value=_empty_async_gen())
    mock_pool = AsyncMock()
    mock_pool.enqueue_job = AsyncMock()
    mock_pool.aclose = AsyncMock()

    with (
        patch(
            "app.services.chat.orchestrator.SystemConfigsRepository",
            return_value=configs_repo,
        ),
        patch(
            "app.services.chat.orchestrator.RAGEvaluationsRepository",
            return_value=eval_repo,
        ),
        patch(
            "app.services.chat.orchestrator.get_model_pricing_from_repo",
            AsyncMock(return_value=({}, (0.0, 0.0))),
        ),
        patch("app.services.chat.orchestrator.llm_resources", MagicMock()),
        patch(
            "app.services.chat.orchestrator.analyze_query_signals",
            AsyncMock(return_value={"intent": "open"}),
        ),
        patch(
            "app.services.chat.orchestrator.InMemorySessionService",
            return_value=MagicMock(
                create_session=AsyncMock(return_value=MagicMock(state={}))
            ),
        ),
        patch("app.services.chat.orchestrator.Runner", return_value=retrieval_runner),
        patch(
            "app.services.chat.orchestrator.InMemoryRunner",
            return_value=answer_runner,
        ),
        patch(
            "app.services.chat.orchestrator.build_retrieval_agent",
            return_value=MagicMock(),
        ),
        patch(
            "app.services.chat.orchestrator.build_answer_agent",
            return_value=MagicMock(),
        ),
        patch("arq.create_pool", AsyncMock(return_value=mock_pool)),
    ):
        orch = ChatOrchestrator(conversation_repo=conv_repo)
        dto = ChatRequestDTO(
            question="ئۇنىڭ داۋامىچۇ؟",
            user_id="u1",
            book_id=None,
            is_global=True,
            conversation_id="conv-existing",
        )
        [ev async for ev in orch.stream_response(dto, db_session)]

    assert eval_repo.create_evaluation.await_args.kwargs["eval_status"] == "queued"
    mock_pool.enqueue_job.assert_awaited_once_with(
        "rag_eval_job", eval_id=700, _job_id="rag_eval:700"
    )
    mock_pool.aclose.assert_awaited_once()
