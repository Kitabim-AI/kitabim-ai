# Chat Orchestration Service (`app/services/chat`)

## Overview
Coordinates conversational AI queries over Uyghur literary works, managing query analysis, catalog shortcuts, exact phrase lookups, agentic retrieval, context grading, and persona-aligned answer synthesis.

## Interface
- `[orchestrator.py:ChatOrchestrator]` — Primary coordinator handling end-to-end chat requests, routing between catalog lookups, exact phrase retrieval, and full agentic RAG.
- `[context.py:ChatRequestDTO]` — Data transfer object holding request context, user identity, conversation history, and scope boundaries.
- `[context.py:ToolDependencies]` — Dependency container providing repository and service references to retrieval tools.
- `[query_signals.py:analyze_query_signals]` — `analyze_query_signals(...)`: Analyzes query intents (catalog, author, content, page reference, entity search).
- `[query_signals.py:repair_json_unescaped_quotes]` — Utility fixing malformed JSON quotes returned by LLM classification.
- `[direct_dispatch.py:try_direct_signal_retrieval]` — Executes deterministic single-tool lookups (`get_current_page`, `get_book_summary`, `search_quran`, and lexical `dictionary` subtypes) directly from Stage 1.5 signals without spinning up `KitabimRetrievalAgent`.
- `[direct_dispatch.py:select_answer_model]` — Routes structured single-source synthesis turns to `rag_gemini_fast_chat_model` while keeping multi-chunk passage/identity/relationship/composite synthesis on `rag_gemini_chat_model`.
- `[exact_phrase.py:run_exact_phrase_retrieval]` — Direct search for exact text phrases across book pages, forwarding section and printed-page metadata.
- `[context_grading.py:_grade_context]` — Filters, deduplicates by `(book_id, page, section_id)`, and grades candidate text chunks for query relevance before final answer construction.
- `[retrieval_agent.py:build_retrieval_agent]` / `[retrieval_agent.py:select_retrieval_tools]` — Assembles the multi-step agentic retrieval ADK agent with static prefix instructions (for Gemini implicit caching), pruned domain-relevant tool subsets, per-turn dynamic intent hints, and minimal/low thinking config.
- `[retrieval_agent.py:ALL_TOOLS]` — Complete registry of tools accessible to the retrieval agent.
- `[answer_agent.py:build_answer_agent]` — Assembles the final answer synthesis ADK agent (`include_contents="none"`, adaptive `thinking_config` via `chat_answer_thinking_config`).
- `[answer_prompts.py:build_answer_instructions]` — Constructs persona instructions, volume constraints, and citation formatting directives.
- `[history.py:format_history_for_analysis]` — Formats and length-bounds recent conversation history turns (`MAX_HISTORY_ASSISTANT_CHARS = 450`) for query reformulation and multi-turn continuity.

## Invariants
- `[orchestrator.py:ChatOrchestrator]` — Bypasses multi-step agent retrieval for verified cached first-turn evaluations (`>= 85%` judge scores), catalog shortcuts, and unambiguous single-tool lookups (`try_direct_signal_retrieval`); caps Answer Agent chunk count via `rag_answer_max_chunks` and mandatorily queues `rag_eval_job` (`gemini-decision-2`) for every synthesized RAG chat turn.
- `[answer_prompts.py:build_answer_instructions]` — Answers must strictly adhere to provided factual context and cite source books and page numbers.
- `[exact_phrase.py:run_exact_phrase_retrieval]` — Restricts phrase search scope to specified books when scope constraints are present.

## Side Effects
- Makes LLM generation calls to Gemini for query analysis, tool execution, and final answer generation.
- Reads and updates chat usage quotas in Redis.
- Records RAG evaluations, token usages, and costs in PostgreSQL.

## Verification
- Run: `pytest packages/backend-core/tests`
