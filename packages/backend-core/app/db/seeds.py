"""Database seeding logic"""

import logging
from app.db.repositories.system_configs_repository import SystemConfigsRepository
from sqlalchemy.ext.asyncio import AsyncSession
from app.utils.observability import log_json

logger = logging.getLogger("app.db.seeds")


async def seed_system_configs(session: AsyncSession):
    """Seed default system configurations if they don't exist"""
    repo = SystemConfigsRepository(session)

    key_migrations = {
        "gemini_chat_model": "rag_gemini_chat_model",
        "gemini_ocr_model": "ocr_gemini_model",
        "gemini_batch_ocr_enabled": "ocr_batch_enabled",
        "gemini_batch_ocr_batch_size": "ocr_batch_size_per_job",
        "gemini_batch_ocr_timeout_hours": "ocr_batch_timeout_hours",
        "gemini_embedding_model": "embed_gemini_model",
        "maintenance_retention_days": "sys_maintenance_retention_days",
        "graph_scanner_batch_size": "kg_scanner_batch_size",
        "gemini_kg_extraction_model": "kg_gemini_extraction_model",
        "knowledge_graph_enabled": "kg_enabled",
        "gemini_ocr_timeout": "ocr_gemini_timeout",
        "gemini_chat_timeout": "rag_gemini_chat_timeout",
        "gemini_embed_timeout": "embed_gemini_timeout",
        "gemini_batch_embedding_enabled": "embed_batch_enabled",
        "gemini_batch_summary_enabled": "summary_batch_enabled",
        "log_level": "sys_log_level",
        "gemini_batch_embedding_timeout_hours": "embed_batch_timeout_hours",
        "gemini_batch_embedding_max_chunks_per_job": "embed_batch_max_chunks_per_job",
        "gemini_batch_embedding_max_retry_count": "embed_batch_max_retry_count",
        "gemini_judge_model": "rag_gemini_judge_model",
        "gemini_reranker_model": "rag_gemini_reranker_model",
        "collection_page_size": "sys_collection_page_size",
        "content_search_snippet_max_chars": "sys_content_search_snippet_max_chars",
    }

    for old_key, new_key in key_migrations.items():
        if old_key == new_key:
            continue
        old_config = await repo.get(old_key)
        if old_config:
            new_config = await repo.get(new_key)
            if not new_config:
                log_json(
                    logger,
                    logging.INFO,
                    "Migrating legacy system config key",
                    old_key=old_key,
                    new_key=new_key,
                )
                await repo.create(
                    key=new_key,
                    value=old_config.value,
                    description=old_config.description,
                )
            await repo.delete_one(old_key)

    defaults = [
        {
            "key": "ocr_max_retry_count",
            "value": "10",
            "description": "Maximum number of OCR retry attempts per page before marking it as error/skipped.",
        },
        {
            "key": "rag_gemini_chat_model",
            "value": "gemini-3.1-flash-lite",
            "description": "Gemini model used for chat responses (reader chat and global chat).",
        },
        {
            "key": "ocr_gemini_model",
            "value": "gemini-3.7-flash",
            "description": "Gemini model used for OCR page processing.",
        },
        {
            "key": "ocr_batch_enabled",
            "value": "true",
            "description": "Globally enable/disable Gemini Batch API for OCR page processing. Set to 'true' to use Batch API (50% cost discount) or 'false' for online real-time OCR.",
        },
        {
            "key": "ocr_batch_size_per_job",
            "value": "50",
            "description": "Maximum number of pages bundled into a single Gemini Batch API job.",
        },
        {
            "key": "ocr_batch_timeout_hours",
            "value": "24",
            "description": "Hours after which a pending/running Gemini Batch API OCR job is considered timed out and marked stale for retry.",
        },
        {
            "key": "embed_gemini_model",
            "value": "gemini-embedding-2",
            "description": "Gemini model used for generating text embeddings (vector search).",
        },
        {
            "key": "sys_maintenance_retention_days",
            "value": "7",
            "description": "Number of days to retain processed pipeline events before automated cleanup.",
        },
        {
            "key": "spell_check_enabled",
            "value": "true",
            "description": "Globally enable/disable background spell check processing.",
        },
        {
            "key": "ocr_max_parallel_pages",
            "value": "1",
            "description": "Maximum number of pages to OCR concurrently within a single OCR job. Set to 1 to process pages strictly one at a time.",
        },
        {
            "key": "summary_gemini_model",
            "value": "gemini-3.7-flash",
            "description": "Gemini model used by summary_job to generate deep book-level Uyghur summaries (falls back to rag_gemini_chat_model if unset).",
        },
        {
            "key": "summary_editor_enabled",
            "value": "true",
            "description": "When true, runs a second-pass literary copy-edit (natural modern Uyghur) and faithful English translation after summary draft generation.",
        },
        {
            "key": "summary_editor_model",
            "value": "gemini-4-carbon",
            "description": "Most capable Gemini model used for Pass 2 book summary Uyghur copy-editing and English translation (runs via Gemini Batch API when summary_batch_enabled=true).",
        },
        {
            "key": "summary_max_chars",
            "value": "3000000",
            "description": "Maximum characters of concatenated book page text sent to the summary LLM before 40%/20%/40% sampling kicks in.",
        },
        {
            "key": "summary_scanner_batch_size",
            "value": "5",
            "description": "Number of books the summary scanner enqueues per run. Increase temporarily to speed up bulk regeneration, then reset to 5.",
        },
        {
            "key": "summary_batch_enabled",
            "value": "true",
            "description": "Globally enable/disable Gemini Batch API for book summary generation. Set to 'true' to use Batch API (50% cost discount) or 'false' for online real-time summary generation.",
        },
        {
            "key": "summary_batch_timeout_hours",
            "value": "24",
            "description": "Timeout threshold in hours after which a pending/running Gemini Batch API summary job is marked failed for retry.",
        },
        {
            "key": "summary_batch_max_retry_count",
            "value": "3",
            "description": "Maximum consecutive summary generation failures per book before automatic summary scanner retries pause.",
        },
        {
            "key": "kg_scanner_batch_size",
            "value": "5",
            "description": "Number of books the graph scanner enqueues per run. Increase temporarily to speed up bulk backfill, then reset to 5.",
        },
        {
            "key": "kg_gemini_extraction_model",
            "value": "gemini-3.1-flash-lite",
            "description": "Gemini model used for entity/relation extraction during knowledge graph indexing.",
        },
        {
            "key": "kg_chunk_batch_size",
            "value": "4",
            "description": "Number of chunks combined into a single LLM call during knowledge graph extraction. Higher values reduce API calls and improve coreference resolution at the cost of larger prompts. Default tuned for 1500-char v2 section chunks (~5 500 chars per call).",
        },
        {
            "key": "kg_max_parallel_chunks",
            "value": "5",
            "description": "Maximum number of concurrent LLM batch calls during knowledge graph extraction. Each call processes kg_chunk_batch_size chunks.",
        },
        {
            "key": "kg_enabled",
            "value": "false",
            "description": "Globally enable/disable knowledge graph extraction and the graph scanner. Set to 'true' to activate.",
        },
        {
            "key": "ocr_scanner_batch_size",
            "value": "10",
            "description": "Maximum number of pages claimed and processed in a single OCR job batch.",
        },
        {
            "key": "ocr_gemini_timeout",
            "value": "300",
            "description": "Timeout in seconds for Gemini OCR vision API calls.",
        },
        {
            "key": "rag_gemini_chat_timeout",
            "value": "60",
            "description": "Timeout in seconds for Gemini chat/text generation API calls.",
        },
        {
            "key": "embed_gemini_timeout",
            "value": "45",
            "description": "Timeout in seconds for Gemini vector embedding API calls.",
        },
        {
            "key": "embed_batch_enabled",
            "value": "false",
            "description": "Globally enable/disable Gemini Batch API embedding processing. Set to 'true' to activate.",
        },
        {
            "key": "sys_log_level",
            "value": "INFO",
            "description": "Global application logging level (DEBUG, INFO, WARNING, ERROR). Configurable dynamically in the System Configs admin panel.",
        },
        {
            "key": "embed_batch_timeout_hours",
            "value": "24",
            "description": "Timeout threshold in hours after which a pending/running batch embedding job is marked stale and retried.",
        },
        {
            "key": "embed_batch_max_chunks_per_job",
            "value": "5000",
            "description": "Maximum number of chunks packaged into a single Gemini Batch API embedding submission per book.",
        },
        {
            "key": "embed_batch_max_retry_count",
            "value": "3",
            "description": "Per-chunk retry ceiling before a failing chunk is skipped during batch embedding ingestion.",
        },
        {
            "key": "rag_judge_scoring_enabled",
            "value": "true",
            "description": "Globally enable/disable async LLM-judge scoring (faithfulness/answer_relevance/context_precision) of RAG chat turns. Set to 'false' to skip scoring and worker dispatch entirely.",
        },
        {
            "key": "rag_chat_cost_enabled",
            "value": "true",
            "description": "Globally show or hide answer cost information (tokens and USD) in chat windows.",
        },
        {
            "key": "rag_gemini_judge_model",
            "value": "gemini-decision-2",
            "description": "Gemini model used for the RAG answer-quality judge (faithfulness/answer_relevance/context_precision scoring via Gemini Decisions API).",
        },
        {
            "key": "rag_reranker_enabled",
            "value": "true",
            "description": "Globally enable/disable LLM-based reranking of retrieved chunks. Adds one Gemini Decisions API call to the live chat request path. Set to 'false' to fall back to the relative-score grading heuristic (_grade_context) with zero behavior change.",
        },
        {
            "key": "rag_gemini_reranker_model",
            "value": "gemini-decision-2",
            "description": "Gemini model used for LLM-based reranking of retrieved chunks (default: gemini-decision-2).",
        },
        {
            "key": "rag_vector_top_k",
            "value": "25",
            "description": "Maximum number of top chunks retrieved during vector similarity search and retained for answer context synthesis. Renamed from rag_top_k — see rag_keyword_top_k / rag_graph_top_k for the other two legs' independent caps.",
        },
        {
            "key": "rag_keyword_top_k",
            "value": "10",
            "description": "Maximum number of chunks returned by the keyword (exact-phrase) retrieval leg. Independent of rag_vector_top_k — bounds the keyword leg even for a common phrase.",
        },
        {
            "key": "rag_graph_top_k",
            "value": "10",
            "description": "Maximum number of knowledge-graph facts fed into RAG context per turn, highest-scoring first.",
        },
        {
            "key": "rag_summary_narrowing_enabled",
            "value": "false",
            "description": 'When true, the chat retrieval agent first narrows content questions to ~30 books by book-summary similarity (search_books_by_summary) before chunk search. When false, it searches chunks across the whole library directly. get_book_summary for "what is this book about" questions is unaffected.',
        },
        {
            "key": "toc_short_work_max_pages",
            "value": "10",
            "description": "Maximum page span a table-of-contents entry may cover to be treated as a lookup-able short work (poem, song) by the ToC-based retrieval shortcut. Entries spanning more pages than this are left to the normal retrieval agent instead. Also caps how much page content is fetched/sent to the LLM for a matched entry — content beyond the cap is truncated with a note rather than dropped silently.",
        },
        {
            "key": "rag_agent_max_llm_calls",
            "value": "12",
            "description": "Hard ceiling on ADK LLM calls per retrieval-agent run (google.adk.RunConfig.max_llm_calls), enforced by the ADK runner itself. AGENT_SYSTEM_PROMPT already asks the model to stop within 6 tool calls (10 for multi-sub-question turns), but that's prose the model can ignore; this is the code-enforced backstop. Set above the prompt's own budget (tool calls + 1 final no-tool-call round) so it only catches genuine runaway loops, not normal completions. When the limit is hit mid-run, the orchestrator logs a warning and proceeds to answer synthesis with whatever evidence was gathered so far, rather than failing the turn.",
        },
        {
            "key": "rag_agent_session_recent_events",
            "value": "6",
            "description": "Caps how many recent events from the retrieval agent's persistent per-conversation ADK session are replayed into each new LLM call. Kept tight (6) because Stage 1.5 already resolves coreference into standalone queries and passes prior book IDs explicitly.",
        },
        {
            "key": "rag_answer_session_recent_events",
            "value": "4",
            "description": "Caps how many recent events are fetched for the answer agent's ADK session (AnswerAgent uses include_contents='none' and receives bounded recent_chat_history directly).",
        },
        {
            "key": "rag_answer_max_chunks",
            "value": "10",
            "description": "Maximum number of top reranked/graded passages fed into KitabimAnswerAgent per turn (decoupled from rag_vector_top_k=25 so vector retrieval maintains broad recall while answer synthesis reads a focused, cost-bounded context).",
        },
        {
            "key": "rag_verified_cache_enabled",
            "value": "true",
            "description": "When true, reuses verified first-turn rag_evaluations answers (all judge scores >= 0.85, no negative feedback, matching scope/categories) at $0 LLM cost.",
        },
        {
            "key": "rag_tiered_answer_model_enabled",
            "value": "true",
            "description": "When true, routes structured single-source answers (dictionary, Quran, book summary, catalog, current page) to rag_gemini_fast_chat_model while keeping multi-chunk passage/identity/relationship/composite synthesis on rag_gemini_chat_model.",
        },
        {
            "key": "rag_gemini_fast_chat_model",
            "value": "gemini-3.1-flash-lite",
            "description": "Fast/low-cost Gemini model used by KitabimAnswerAgent for structured single-source answers when rag_tiered_answer_model_enabled=true.",
        },
        {
            "key": "sys_collection_page_size",
            "value": "40",
            "description": "Batch size for infinite-scroll pagination on the library shelves and home search results.",
        },
        {
            "key": "sys_content_search_snippet_max_chars",
            "value": "500",
            "description": "Maximum character length of content search result snippets displayed in the Home 'Content' search tab.",
        },
        {
            "key": "sys_llm_model_pricing",
            "value": '{"gemini-2.5-flash": {"input": 0.30, "output": 2.50, "cached_input": 0.03}, "gemini-2.5-flash-lite": {"input": 0.10, "output": 0.40, "cached_input": 0.01}, "gemini-2.5-pro": {"input": 0.75, "output": 3.75, "cached_input": 0.075}, "gemini-3.1-flash-lite": {"input": 0.25, "output": 1.50, "cached_input": 0.025}, "gemini-3.5-flash-lite": {"input": 0.30, "output": 2.50, "cached_input": 0.03}, "gemini-3.6-flash": {"input": 0.75, "output": 3.75, "cached_input": 0.075}, "gemini-3.7-flash": {"input": 0.75, "output": 3.75, "cached_input": 0.075}, "gemini-3.8-flash": {"input": 0.75, "output": 3.75, "cached_input": 0.075}, "gemini-3.8-flash-tts": {"input": 0.50, "output": 9.00}, "gemini-3.8-flash-lite-tts": {"input": 0.50, "output": 6.00}, "gemini-4-hydrogen": {"input": 1.50, "output": 7.50, "cached_input": 0.075}, "gemini-4-neon": {"input": 3.00, "output": 15.00, "cached_input": 0.15}, "gemini-4-argon": {"input": 4.00, "output": 20.00, "cached_input": 0.20}, "gemini-4-carbon": {"input": 4.00, "output": 20.00, "cached_input": 0.20}, "gemini-embedding-001": {"input": 0.15, "output": 0.0}, "gemini-embedding-2": {"input": 0.20, "output": 0.0}, "_fallback": {"input": 0.30, "output": 2.50}}',
            "description": "JSON dictionary of Gemini model pricing (USD per 1M tokens) for input, cached_input, and output tokens.",
        },
        {
            "key": "sys_max_book_upload_mb",
            "value": "500",
            "description": "Maximum allowed book upload file size in megabytes (MB).",
        },
        {
            "key": "sys_docx_page_char_size",
            "value": "2000",
            "description": "Target character count per page when splitting DOCX files that lack native page-break markers.",
        },
        {
            "key": "auth_usercheck_enabled",
            "value": "true",
            "description": "Enable pre-signup UserCheck email domain verification when USERCHECK_ENABLED=true (true/false)",
        },
        {
            "key": "auth_blocked_email_domains",
            "value": "xintaitong.com",
            "description": "Comma-separated root email domains blocked from new OAuth signups (matches exact domain and subdomains)",
        },
        {
            "key": "tts_enabled",
            "value": "true",
            "description": "Globally enable/disable Gemini TTS audio playback for question answers in Global and Reader chat (true/false).",
        },
        {
            "key": "tts_gemini_model",
            "value": "gemini-3.8-flash-tts",
            "description": "Gemini TTS model used for synthesizing question answers. Required for Uyghur support (no fallback).",
        },
        {
            "key": "tts_default_voice",
            "value": "Sadaltager",
            "description": "Default Gemini TTS prebuilt voice name (or custom voice_... ID) used for question answer narration.",
        },
        {
            "key": "tts_default_style",
            "value": "calm, clear, articulate narrator",
            "description": "English speech_metadata.style delivery instruction passed to Gemini TTS.",
        },
        {
            "key": "tts_gemini_timeout",
            "value": "90",
            "description": "Timeout in seconds for Gemini TTS streaming API calls.",
        },
        {
            "key": "tts_max_chars",
            "value": "5000",
            "description": "Maximum normalized character length synthesized per question answer.",
        },
        {
            "key": "tts_limit_reader",
            "value": "15",
            "description": "Daily uncached TTS synthesis limit for reader role (cached replays are free and unlimited).",
        },
        {
            "key": "tts_limit_editor",
            "value": "50",
            "description": "Daily uncached TTS synthesis limit for editor role (cached replays are free and unlimited; admin is unlimited).",
        },
        {
            "key": "security_turnstile_enabled",
            "value": "false",
            "description": "Require a Cloudflare Turnstile kitabim_web_clearance cookie on Web channel API requests when TURNSTILE_SECRET_KEY is configured (true/false).",
        },
        {
            "key": "security_enforce_get_attestation",
            "value": "false",
            "description": "Enforce multi-client verification (iOS App Attest JWT, Web Origin/clearance, or Staff CLI auth) on non-exempt GET /api/* endpoints as well as mutations (true/false).",
        },
        {
            "key": "rag_morphology_bm25_enabled",
            "value": "false",
            "description": "When true (and idx_chunks_bm25_text exists), fuses pgvector cosine retrieval with pg_textsearch morphology-aware Uyghur BM25 over chunks.bm25_text via Reciprocal Rank Fusion (k=60).",
        },
        {
            "key": "rag_morphology_bm25_top_k",
            "value": "25",
            "description": "Maximum candidate chunks fetched from pg_textsearch morphology-aware Uyghur BM25 before Reciprocal Rank Fusion with pgvector.",
        },
        {
            "key": "sys_library_spotlight_categories",
            "value": "[]",
            "description": "JSON list of up to 5 book categories used to randomly select one book per category for the Library Discover Hero Spotlight carousel. Leave empty ([]) to fall back to the top 5 categories by book count.",
        },
    ]

    for item in defaults:
        existing = await repo.get(item["key"])
        if not existing:
            log_json(
                logger,
                logging.INFO,
                "Seeding system config",
                key=item["key"],
                value=item["value"],
            )
            await repo.create(**item)

    await session.commit()
