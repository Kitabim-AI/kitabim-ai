# `feature/uly-support` — ULY (Uyghur Latin Yëziqi) UI & Full Content Support

Adds full **ULY** (January 2008 Wikipedia standard, `https://en.wikipedia.org/wiki/Uyghur_Latin_alphabet`) UI and content support at the `/uly/` subpath, reusing the existing English LTR layout architecture and keeping all database records, OCR, embeddings, graph data, and RAG answers canonical in UEY.

## Key Design Decisions
- **Subpath & Locale:** `/uly/` (`localStorage('kitabim_language') = 'uly'`, HTML `lang="ug-Latn" dir="ltr"`).
- **2008 Wikipedia ULY Rules:**
  - `ې` → `Ë`/`ë` (ISO/IEC 8859-1 compliant; reverse converter also accepts legacy `é`/`É`).
  - Word-initial hamza (`ئ` + vowel) dropped (`ئۇيغۇر` → `uyghur`).
  - Medial hamza (`ئ` + vowel) emits ASCII `'` per BGN/PCGN 2023 & UKIJ (`مۇئامىلە` → `mu'amile`, `سائەت` → `sa'et`, `ئائىلە` → `a'ile`, `قۇرئان` → `qur'an`, `مەسئۇل` → `mes'ul`); `ulyToUey()` still restores `ئ` even when omitted on input.
  - Digraph breaks emit ASCII `'` (`ن`+`غ` → `n'gh` e.g. `wijdan'gha`, `ن`+`گ` → `n'g`, `س`+`ھ` → `s'h`, `ز`+`ھ` → `z'h`).
  - Diacriticized Arabic/Quranic script, URLs, markdown syntax/citation `ref:` targets, fenced code blocks, HTML tags, `{{placeholders}}`, and `[CRLF]` tokens are preserved untouched.
- **Assistant Brand Name:** **`Zërekchaq`** in ULY (English UI remains `Zérekchaq`).
- **Canonical Data Safety:** Zero DB migrations; editor/admin write forms (Reader edit mode, dictionary CRUD) remain in canonical UEY.
- **Backend Compatibility:** `Accept-Language: uly` and `?language=uly` map cleanly to `ug` for RAG retrieval, featured questions, cached answers, and TTS. `/api/share/book` and `/api/share/page` support `?lang=uly` with `/uly/` deep links and ULY OpenGraph metadata.

## Main Changes
- **Transliteration Engines & Generator:**
  - `apps/frontend/src/utils/uyghurTranslit.ts`
  - `packages/backend-core/app/utils/uyghur_translit.py`
  - `packages/backend-core/tests/fixtures/uyghur_translit_cases.json`
  - `scripts/convert_ug_to_uly.py` → generates `apps/frontend/src/locales/uly.json` (1,167 keys, 100% parity with `ug.json`)
- **Routing, i18n, Input & Shared LTR CSS:**
  - `apps/frontend/src/i18n/{i18n.ts,localePath.ts,I18nContext.tsx}`, `apps/frontend/src/context/AppContext.tsx`
  - `apps/frontend/index.html`, `apps/frontend/index.css` (migrated `html[lang="en"]` rules to `html[dir="ltr"]` so ULY inherits LTR layout automatically)
  - `apps/frontend/src/components/common/LanguageSwitcher.tsx`, `apps/frontend/src/hooks/useUyghurInput.ts`, `Navbar.tsx`, `AuthButton.tsx`, `Modal.tsx`, `NotificationContainer.tsx`
- **Localization Helpers & All Content Views:**
  - `bookLocalization.ts`, `categories.ts`, `uyghurAlphabet.ts`, `quranUtils.ts`, `shareText.ts`, `geminiService.ts`
  - `MarkdownContent.tsx`, `HomeView.tsx` (with `ë / ö / ü / '` quick-insert strip), `HomeSearchTabResults.tsx`, `LookupResultsList.tsx`, `ContentResultsList.tsx`, `QuranResultsList.tsx`, `SpellCheckResult.tsx`, `ProverbDisplay.tsx`, `QuestionRotator.tsx`, `BookCard.tsx`, `BookPreviewModal.tsx`, `LibraryBookCover.tsx`, `LibraryDiscoverView.tsx`, `LibraryView.tsx`, `ReaderView.tsx`, `PageItem.tsx`, `ChatInterface.tsx`, `useChat.ts`, `ReferenceModal.tsx`, `DictionaryView.tsx` + all 7 dictionary panels, `QuranView.tsx`, `GraphView.tsx`, `ShareModal.tsx`, `ShareChatModal.tsx`, `ShareSearchResultModal.tsx`
- **Backend:**
  - `services/backend/main.py`, `services/backend/api/endpoints/{share_router.py,questions_router.py,chat_router.py}`
- **Tests:**
  - `apps/frontend/src/tests/i18n/ulySupport.test.tsx`
  - `packages/backend-core/tests/app/utils/uyghur_translit_test.py`

## Verification
- Frontend: `npm --prefix apps/frontend test`
- Backend: `pytest packages/backend-core/tests/app/utils/uyghur_translit_test.py services/backend/tests/api/endpoints/share_router_test.py services/backend/tests/api/endpoints/questions_router_test.py`
- Locale check: `python3 scripts/convert_ug_to_uly.py --check`
- Local rebuild: `./deploy/local/rebuild-and-restart.sh all`
