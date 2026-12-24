# Database Migrations (`migrations`)

## Overview
Provides sequential SQL migration scripts and rollbacks for the Kitabim AI PostgreSQL database schema, including tables, indexes, extensions (such as `pg_trgm` and `vector`), and initial system configuration seeds.

## Interface
- `[001_initial_baseline.sql:books]` — Book metadata, pipeline milestones, and processing flags.
- `[001_initial_baseline.sql:pages]` — Per-page OCR text, status, page offsets, and milestone states.
- `[001_initial_baseline.sql:chunks]` — Extracted text chunks with vector embeddings.
- `[001_initial_baseline.sql:users]` — User accounts, authentication providers, and role access.
- `[001_initial_baseline.sql:refresh_tokens]` — Hashed JWT refresh tokens and expiration metadata.
- `[001_initial_baseline.sql:system_configs]` — Key-value system configuration store.
- `[001_initial_baseline.sql:user_chat_usage]` — Daily chat usage quota tracking per user/IP.
- `[001_initial_baseline.sql:book_summaries]` — Book summaries and chapter abstracts.
- `[001_initial_baseline.sql:auto_correct_rules]` — Uyghur spell-check auto-correct mappings.
- `[001_initial_baseline.sql:page_spell_issues]` — Logged spell check issues per page.
- `[041_add_agent_metrics_to_rag_evaluations.sql:rag_evaluations]` — RAG query evaluation and metrics.
- `[058_rename_dictionary_to_words_and_create_new_dictionary.sql:words]` — Base Uyghur lexicon vocabulary.
- `[058_rename_dictionary_to_words_and_create_new_dictionary.sql:dictionary]` — Multi-dictionary entry definitions.
- `[059_create_synonyms_table.sql:synonyms]` — Uyghur synonym word pairs.
- `[060_create_history_dictionary.sql:history_dictionary]` — Historical terms, definitions, and aliases.
- `[062_create_names_dictionary.sql:names_dictionary]` — Uyghur proper name lexicon.
- `[064_create_english_uyghur_dictionary.sql:english_uyghur_dictionary]` — English-Uyghur bilingual dictionary.
- `[067_create_quran_table.sql:quran]` — Quran verses with translations and vector embeddings.
- `[070_add_batch_ocr_jobs.sql:batch_ocr_jobs]` — Asynchronous batch OCR tracking jobs.
- `[071_add_batch_embedding_jobs.sql:batch_embedding_jobs]` — Batch embedding generation jobs.
- `[072_add_conversations.sql:conversations]` — User chat conversation threads.
- `[072_add_conversations.sql:conversation_messages]` — Individual messages within conversation threads.
- `[075_add_entity_resolution_tables.sql:graph_resolution_queue]` — Entity resolution queue for claiming Neo4j nodes.
- `[075_add_entity_resolution_tables.sql:graph_resolution_reviews]` — Admin review queue for ambiguous resolution cases.
- `[075_add_entity_resolution_tables.sql:graph_merge_log]` — Pre-merge snapshot log enabling unmerge.
- `[078_create_batch_history_extraction_jobs.sql:batch_history_extraction_jobs]` — Batch history extraction jobs.
- `[079_create_history_dictionary_staging.sql:history_dictionary_staging]` — Staging table for extracted history terms.
- `[080_add_history_facts.sql:history_facts]` — Extracted historical facts and citations.
- `[091_add_batch_llm_spell_check_jobs.sql:batch_llm_spell_check_jobs]` — Batch LLM spell check jobs.
- `[095_create_reading_progress.sql:reading_progress]` — User reading progress tracking.
- `[096_create_bookmarks.sql:bookmarks]` — User bookmarked pages.
- `[097_seed_max_book_upload_mb_system_config.sql:system_configs]` — Seeds `max_book_upload_mb` upload size configuration.
- `[098_seed_rag_summary_narrowing_config.sql:system_configs]` — Seeds RAG summary narrowing configuration keys.
- `[099_normalize_book_categories.sql:books]` — Normalizes book category tags across `books.categories`.
- `[100_add_gemini_llm_spell_check_timeout_config.sql:system_configs]` — Historical LLM spell-check timeout configuration (retired in `102`).
- `[101_add_book_structure_and_section_chunking.sql:book_sections]` — Adds `book_sections` hierarchy, `books.structure_milestone` and backfill provenance columns, `pages.detected_page_number`, and `chunks` section/page-span/hash columns.
- `[102_drop_llm_spell_check_and_history_staging.sql:pages]` — Drops retired LLM spell-check and history concept extraction/staging tables, columns, and system configs.
- `[103_strip_hypothetical_queries_from_book_summaries.sql:book_summaries]` — Strips retired Section 6 (`Hypothetical Queries`) and renumbers Section 7 (`Keywords`) to Section 6 in `book_summaries.summary`.
- `[104_add_book_auto_correct_milestone.sql:books]` — Adds `books.auto_correct_milestone` tracking book-wide optical OCR auto-heal / auto-correct runs (`book_auto_correct_job`).
- `[105_add_tts_tables_and_configs.sql:tts_audio_cache]` — Creates `tts_audio_cache` and `user_tts_usage` tables and seeds Gemini Q&A TTS runtime and role-quota keys in `system_configs`.
- `[106_add_normalized_trgm_index_on_words.sql:words]` — Adds GIN trigram expression index `idx_words_norm_trgm` on normalized `words.word` for fast spell-check suggestions and drops duplicate `idx_words_trgm`.
- `[107_rename_arabic_category_to_quran_tafsir.sql:books]` — Renames legacy Arabic category tags to `قرئان تەپسىرى` across `books.categories`.
- `[108_clean_legacy_book_summaries_and_seed_model.sql:book_summaries]` — Seeds `summary_gemini_model` (`gemini-3.7-flash`) in `system_configs` and strips retired sections (`Domain`, `Topic Coverage`, `Places/Orgs` sub-bullets, `Keywords`, English header labels, and indexing preambles) from `book_summaries.summary` without clearing embeddings.
- `[109_update_model_pricing_system_config.sql:system_configs]` — Updates `sys_llm_model_pricing` in `system_configs` to current December 2026 Gemini Developer API Paid Tier Standard rates across Gemini 2.5, 3.x, 4, TTS, and Embedding models.
- `[110_add_chat_cost_optimization_configs.sql:system_configs]` — Seeds chat cost optimization configuration toggles in `system_configs`.
- `[111_add_ios_app_attest_keys.sql:ios_app_attest_keys]` — Creates `ios_app_attest_keys` storing verified Apple `DCAppAttestService` public keys, environments, and monotonic assertion counters, and seeds `security_turnstile_enabled` / `security_enforce_get_attestation`.
- `[112_add_batch_summary_jobs.sql:batch_summary_jobs]` — Adds `batch_summary_jobs` tracking table, `books.summary_retry_count`, and seeds `summary_batch_enabled` (`true`), `summary_batch_timeout_hours`, and `summary_batch_max_retry_count` in `system_configs`.
- `[113_add_chunks_morphology_bm25.sql:chunks]` — Adds morphology-aware lemmatized Uyghur `bm25_text` support on `chunks`.
- `[114_import_imla_words.sql:words]` — Imports 51,623 new Uyghur words (`len >= 2`) from Uighursoft IMLA (`UIGHUR.DAT`) into `words` with `ON CONFLICT (word) DO NOTHING`.
- `[115_import_tilkandict_words.sql:words]` — Imports 23,004 new single Uyghur words (`len >= 3`) from TilkanDict (`dict.db`: `ug_cn`, `ug_ug`, `ug_en`) into `words` with `ON CONFLICT (word) DO NOTHING`.
- `[116_import_tilkandict_ug_ug_dictionary_part1.sql:dictionary]` — Imports missing Uyghur-Uyghur explanatory dictionary entries from TilkanDict (`dict.db`: `ug_ug`, part 1/2, 7,643 entries) into `dictionary` with `ON CONFLICT (word) DO NOTHING`.
- `[117_import_tilkandict_ug_ug_dictionary_part2.sql:dictionary]` — Imports missing Uyghur-Uyghur explanatory dictionary entries from TilkanDict (`dict.db`: `ug_ug`, part 2/2, 7,153 entries) into `dictionary` with `ON CONFLICT (word) DO NOTHING`.
- `[118_import_tilkandict_en_ug_single_words_part1.sql:english_uyghur_dictionary]` — Imports new single-word English-Uyghur entries from TilkanDict (`dict.db`: `en_ug`, part 1/3, 23,580 entries) into `english_uyghur_dictionary` with `ON CONFLICT (english) DO NOTHING`.
- `[119_import_tilkandict_en_ug_single_words_part2.sql:english_uyghur_dictionary]` — Imports new single-word English-Uyghur entries from TilkanDict (`dict.db`: `en_ug`, part 2/3, 23,876 entries) into `english_uyghur_dictionary` with `ON CONFLICT (english) DO NOTHING`.
- `[120_import_tilkandict_en_ug_single_words_part3.sql:english_uyghur_dictionary]` — Imports new single-word English-Uyghur entries from TilkanDict (`dict.db`: `en_ug`, part 3/3, 16,202 entries) into `english_uyghur_dictionary` with `ON CONFLICT (english) DO NOTHING`.
- `[121_import_tilkandict_en_ug_phrases_part1.sql:english_uyghur_dictionary]` — Imports new multi-word English-Uyghur entries from TilkanDict (`dict.db`: `en_ug`, part 1/5, 23,435 entries) into `english_uyghur_dictionary` with `ON CONFLICT (english) DO NOTHING`.
- `[122_import_tilkandict_en_ug_phrases_part2.sql:english_uyghur_dictionary]` — Imports new multi-word English-Uyghur entries from TilkanDict (`dict.db`: `en_ug`, part 2/5, 23,844 entries) into `english_uyghur_dictionary` with `ON CONFLICT (english) DO NOTHING`.
- `[123_import_tilkandict_en_ug_phrases_part3.sql:english_uyghur_dictionary]` — Imports new multi-word English-Uyghur entries from TilkanDict (`dict.db`: `en_ug`, part 3/5, 23,740 entries) into `english_uyghur_dictionary` with `ON CONFLICT (english) DO NOTHING`.
- `[124_import_tilkandict_en_ug_phrases_part4.sql:english_uyghur_dictionary]` — Imports new multi-word English-Uyghur entries from TilkanDict (`dict.db`: `en_ug`, part 4/5, 24,140 entries) into `english_uyghur_dictionary` with `ON CONFLICT (english) DO NOTHING`.
- `[125_import_tilkandict_en_ug_phrases_part5.sql:english_uyghur_dictionary]` — Imports new multi-word English-Uyghur entries from TilkanDict (`dict.db`: `en_ug`, part 5/5, 17,859 entries) into `english_uyghur_dictionary` with `ON CONFLICT (english) DO NOTHING`.
- `[126_create_uyghur_english_dictionary.sql:uyghur_english_dictionary]` — Creates `uyghur_english_dictionary` table with unique `uyghur` index, `letter_group` index, and `pg_trgm` GIN index.
- `[127_import_tilkandict_ug_en_part1.sql:uyghur_english_dictionary]` — Imports Uyghur-English dictionary entries from TilkanDict (`dict.db`: `ug_en`, part 1/7, 20,112 entries).
- `[128_import_tilkandict_ug_en_part2.sql:uyghur_english_dictionary]` — Imports Uyghur-English dictionary entries from TilkanDict (`dict.db`: `ug_en`, part 2/7, 19,321 entries).
- `[129_import_tilkandict_ug_en_part3.sql:uyghur_english_dictionary]` — Imports Uyghur-English dictionary entries from TilkanDict (`dict.db`: `ug_en`, part 3/7, 19,591 entries).
- `[130_import_tilkandict_ug_en_part4.sql:uyghur_english_dictionary]` — Imports Uyghur-English dictionary entries from TilkanDict (`dict.db`: `ug_en`, part 4/7, 21,455 entries).
- `[131_import_tilkandict_ug_en_part5.sql:uyghur_english_dictionary]` — Imports Uyghur-English dictionary entries from TilkanDict (`dict.db`: `ug_en`, part 5/7, 20,770 entries).
- `[132_import_tilkandict_ug_en_part6.sql:uyghur_english_dictionary]` — Imports Uyghur-English dictionary entries from TilkanDict (`dict.db`: `ug_en`, part 6/7, 20,886 entries).
- `[133_import_tilkandict_ug_en_part7.sql:uyghur_english_dictionary]` — Imports Uyghur-English dictionary entries from TilkanDict (`dict.db`: `ug_en`, part 7/7, 19,810 entries).
- `[134_create_chunk_bm25_sidecar.sql:chunks]` — Adds morphology-aware BM25 sidecar column/index on `chunks`.
- `[135_switch_reranker_and_judge_to_decision2.sql:system_configs]` — Switches `rag_gemini_reranker_model` and `rag_gemini_judge_model` to `gemini-decision-2`, removes `rag_judge_followup_sample_rate` selective sampling, and adds `gemini-decision-1` / `gemini-decision-2` rates to `sys_llm_model_pricing`.
- `[136_add_language_to_rag_evaluations.sql:rag_evaluations]` — Adds indexed `language VARCHAR(8) NOT NULL DEFAULT 'ug'` column on `rag_evaluations` to isolate verified answer caches, homepage featured questions, and admin question filtering per language (`ug` | `en`).
- `[137_add_summary_en_and_polish_stage.sql:book_summaries]` — Adds nullable `book_summaries.summary_en TEXT`, adds `batch_summary_jobs.stage` (`'draft' | 'polish'` with CHECK constraint) for 2-pass summary generation (Draft → Uyghur copy-edit + English translation), and seeds `summary_editor_enabled` (`true`) and `summary_editor_model` (`gemini-4-carbon`) in `system_configs`.
- `[138_add_book_title_author_en.sql:books]` — Adds nullable `books.title_en TEXT` and `books.author_en TEXT` columns for English UI display of book titles and Latin-script author names.

## Invariants
- `[001_initial_baseline.sql:books]` — Migrations `002`-`033` are squashed into `001_initial_baseline.sql`; active sequential numbering begins at `034`.
- Migration files follow sequential naming pattern `NNN_description.sql` and rollback pattern `NNN_rollback_description.sql`.
- All migration DDL/DML scripts must be wrapped in atomic transaction blocks (`BEGIN; ... COMMIT;`).

## Side Effects
- Mutates PostgreSQL schema definitions, constraints, tables, columns, and indexes.
- Inserts or deletes default configuration and seed data rows.

## Verification
- Run: `pytest packages/backend-core/tests`

## Migration Guide & Operations

### Migration Naming Convention
Migrations follow the pattern: `NNN_description.sql`
- `NNN` = Sequential migration number (e.g., 089)
- `description` = Brief description of the migration

### Running Migrations

#### Local Development
```bash
# Run a specific migration on local database
psql -h localhost -p 5432 -U omarjan -d kitabim-ai -f packages/backend-core/migrations/089_remove_dead_system_configs.sql
```

#### Production
Using the migration runner script:
```bash
# From project root
./scripts/run_migration_prod.sh 089
```

### Rollback Migrations
Rollback migrations follow the pattern: `NNN_rollback_description.sql`

To rollback a migration:
```bash
# Local
psql -h localhost -p 5432 -U omarjan -d kitabim-ai \
  -f packages/backend-core/migrations/089_rollback_remove_dead_system_configs.sql

# Production
./scripts/run_migration_prod.sh 089_rollback
```
