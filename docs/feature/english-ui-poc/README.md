# `feature/english-ui-poc` — Bilingual English UI & Cross-Lingual Chat

Summary of changes introduced on branch `feature/english-ui-poc` since the previous documentation sync (`c0c83503`).

## What Changed

### 1. Bilingual UI & `/en/` Subpath Routing
- Uyghur (`ug`, RTL) remains the default at `/`; English (`en`, LTR) is served at `/en/` on the same origin (shared cookies, zero Nginx/DNS/SSL/OAuth/Turnstile changes).
- Pre-paint detection in `apps/frontend/index.html` sets `lang="en" dir="ltr"` and syncs `localStorage('kitabim_language')`.
- `apps/frontend/src/i18n/localePath.ts`, `I18nContext.tsx`, and `AppContext.tsx` preserve `/en/` across navigation, `popstate`, deep links, and language toggles.
- Brand name for the global assistant in English is **`Zérekchaq`** (matching Uyghur `زېرەكچاق`).
- Converted layouts, modals, dropdowns, admin panels, GraphView, QuranView, DictionaryView, JoinUsView, SpellCheck views, and share modals to CSS logical properties (`ps-*`/`pe-*`, `ms-*`/`me-*`, `start-*`/`end-*`, `text-start`) with zero regressions to Uyghur RTL.
- Fixed clipped English nav descenders (`leading-normal` instead of `leading-none overflow-hidden`) and squished social share icons (`shrink-0`, `flex-auto` button rows).

### 2. Cross-Lingual RAG Chat & Per-Language Question Isolation
- `ChatRequest.validate_question` accepts English (Latin) or Uyghur (Arabic-script) questions (max 500 chars).
- Answer language follows the active UI language (`Accept-Language` / `response_lang`). English UI always answers in English even when quoting Uyghur sources.
- Migration **`136_add_language_to_rag_evaluations.sql`** adds indexed `rag_evaluations.language VARCHAR(8) NOT NULL DEFAULT 'ug'`.
- `/api/questions/{featured,featured/answer,admin/questions}` and `/api/chat/recent-questions` accept optional `?language=ug|en`.
- `AdminQuestions.tsx` adds **`All | UG | EN`** filter pills, language badges, and content-aware `dir`/`lang` rendering in `QuestionDetailModal.tsx`.

### 3. Localized Book Metadata, Two-Pass Summaries & Share Previews
- Migration **`137_add_summary_en_and_polish_stage.sql`**: adds `book_summaries.summary_en`, `batch_summary_jobs.stage` (`'draft' | 'polish'`), `summary_editor_enabled` (`true`), and `summary_editor_model` (`gemini-4-carbon`).
- Migration **`138_add_book_title_author_en.sql`**: adds nullable `books.title_en` and `books.author_en`.
- Backend exposes `titleEn` / `authorEn` across `Book`, `ContentSearchHit`, `Conversation`, graph chunk detail, `RagQuestionAdmin`, `RandomBookOut`, `page_hits`, and bookmarks.
- Frontend centralizes display fallback via `apps/frontend/src/utils/bookLocalization.ts` (`getBookDisplayTitle` / `getBookDisplayAuthor`) across Library, Discover, Reader, Search, Chat, Graph, Share, Spell-Check, and Admin screens.
- `ShareModal`, `ShareChatModal`, `ShareSearchResultModal`, and `/api/share/{book,page}` preserve `/en/` deep links and support `?lang=en` for English OpenGraph metadata.

### 4. Related Platform Updates Since `c0c83503`
- **Library UX parity:** Clicking a book card in All Books opens `BookPreviewModal` first (matching Discover); clicking either the short synopsis text or `more...` in the Discover Hero Spotlight carousel opens `BookPreviewModal`.
- **Home search bar:** Consolidated 5 dictionary sub-targets into `DictionaryScopeDropdown` under the `Dictionary` tab (7 top-level tabs).
- **Reader & PDF.js:** Added `BookCoverPage` (`apps/frontend/src/components/reader/BookCoverPage.tsx`) and vendored `pdf.js` (`3.11.174`) locally under `apps/frontend/public/vendor/pdfjs/`.
- **JWT allowlist config:** Added optional `JWT_ALLOWED_ALGORITHMS` configuration support (`e2fa2c81`).
- **Desktop OCR client:** Added resumable multi-book `clients/kitabim-ocr/batch_ocr.py`.

## Deployment / Migration Checklist

Apply these migrations **before** deploying/rebuilding `backend` and `worker` against any database:

1. `136_add_language_to_rag_evaluations.sql`
2. `137_add_summary_en_and_polish_stage.sql`
3. `138_add_book_title_author_en.sql`

*(Rollback counterparts exist as `136_rollback_*.sql`, `137_rollback_*.sql`, and `138_rollback_*.sql`.)*

## Verification
- Frontend: `npm --prefix apps/frontend test` (Vitest)
- Backend: `pytest services/backend/tests/api/endpoints/share_router_test.py services/backend/tests/api/endpoints/questions_router_test.py packages/backend-core/tests/app/models/schemas_test.py tests/app/services/chat/english_ui_chat_test.py`
