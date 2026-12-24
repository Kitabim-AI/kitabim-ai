# Uyghur Cyrillic (`cyr` / `ug-Cyrl`) Support

Adds full UI and content display support for **Uyghur Cyrillic** at the `/cyr/` subpath (LTR, `lang="ug-Cyrl" dir="ltr"`), keeping PostgreSQL, OCR, embeddings, graph data, and RAG answers canonical in **UEY (`ug`)**.

## Design Summary

- **Locale code & subpath:** `cyr` at `/cyr/` (`Уйғурчә`, badge `CYR`, assistant name `Зерәкчақ`).
- **Authentic orthography:**
  - Standard Uyghur Cyrillic alphabet (`а ә б п т җ ч х д р з ж с ш ғ ф қ к г ң л м н һ о у ө ү в е и й`).
  - Word-initial hamza (`ئ`) dropped (`уйғур`, `адәм`, `елим`).
  - Intervocalic hamza omitted (`муамилә`, `саәт`, `аилә`, `муәллим`, `қаидә`).
  - Post-consonantal hamza before vowel emits hard sign `ъ` (`қуръан`, `мәсъул`, `сүръәт`, `җәмъий`).
  - Iotated vowels: `يا` → `я`, `يۇ` → `ю`; keeps `يې` → `йе`, `يە` → `йә`, `يو` → `йо`, `ئې` → `е`.
  - Reverse conversion (`cyrToUey` / `cyr_to_uey`) tolerates both omitted and explicit `ъ`.
  - Preserves native `«»` quotes, converts `،؛؟` and Eastern Arabic-Indic digits `٠-٩`, and leaves Arabic/Quranic script intact.
- **Unified script dispatcher:** `apps/frontend/src/utils/uyghurScript.ts` centralizes ULY (`uly`) and Cyrillic (`cyr`) display conversion, Markdown rendering, reverse input→UEY mapping, short page badges (`-бәт`), and list separators.
- **Dual soft keyboard:** `HomeView.tsx` renders a dual Cyrillic / UEY keyboard (top highlighted row for `ә ғ җ қ ң ө ү һ я ю ъ` + Russian JCUKEN rows below, each key displaying its UEY equivalent).
- **Backend compatibility:**
  - `services/backend/main.py`: maps `Accept-Language: cyr` and `uly` to `ug`.
  - `services/backend/api/endpoints/questions_router.py` and `chat_router.py`: accept `language=cyr` and normalize to `ug`.
  - `services/backend/api/endpoints/share_router.py`: serves `ug-Cyrl` LTR OG tags and `/cyr/` deep links for `?lang=cyr`.
  - `packages/backend-core/app/models/schemas.py`: `ChatRequest.validate_question` allows Cyrillic (`\u0400-\u04FF`).

## Locale Regeneration & Checks

```bash
python3 scripts/convert_ug_to_cyr.py
python3 scripts/convert_ug_to_cyr.py --check
python3 scripts/convert_ug_to_uly.py --check
```

## Shared Golden Fixture

Both frontend and backend tests validate against:

- `packages/backend-core/tests/fixtures/uyghur_cyrillic_cases.json`
- `apps/frontend/src/tests/i18n/cyrillicSupport.test.tsx`
- `packages/backend-core/tests/app/utils/uyghur_cyrillic_test.py`

## Follow-Up Fixes

- `LibraryDiscoverView.tsx`: Converted Continue Reading shelf titles for ULY/Cyrillic and dropped `uyghur-text` on Hero Spotlight `<h1>` and Continue Reading controls in LTR scripts.
- `ReadingHistoryTab.tsx`: Converted titles and authors for ULY/Cyrillic and dropped `uyghur-text` on the last-read page badge in LTR scripts.
- `BookmarksTab.tsx`: Converted cover image `alt` text for ULY/Cyrillic.
