"""Aggregated Netflix-style library showcase builder.

Computes curated shelves (Featured Spotlight, Most Viewed, Recently Added,
Trending in Zerekchaq AI, Multi-Volume & Author Collections, Category Rows,
and Short Weekend Reads) from PostgreSQL so the frontend Library Discover view
renders in a single cached request.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
from collections import Counter, defaultdict
from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Book as BookDB, BookSummary, RAGEvaluation, ReadingProgress
from app.models.schemas import (
    AiTrendingBookItem,
    Book as BookSchema,
    CategoryShelfRow,
    CuratedCollectionItem,
    FeaturedBookSpotlight,
    LibraryCategoryCount,
    LibraryShowcaseResponse,
)
from app.services.storage_service import storage
from app.utils.categories import normalize_categories

# Boilerplate phrases found in structured RAG-indexing summary intros/headers
_BOILERPLATE_MARKERS = (
    "سېمانتىك ئىزدەش",
    "ئىندېكسلاندى",
    "تەييارلانغان ئومۇمىي خۇلاسىسى",
    "ئىزدەشكە ئەلالاشتۇرۇلغان",
    "تۈرى (Domain)",
    "تۈرى",
    "Domain",
)

_OVERVIEW_SECTION_RE = re.compile(
    r"(?:^|\n)\s*(?:#+\s*)?\*{0,2}[12]\.\s*\*{0,2}[^\n]*?(?:بايان|Overview|خۇلاسە|مەزمۇن)[^\n:：]*(?:[:：]\*{0,2}\s*\n*|\*{0,2}\s*\n+)(.+?)(?=\n\s*(?:#+\s*)?\*{0,2}[2-9]\.|\Z)",
    re.DOTALL | re.IGNORECASE,
)

_DOMAIN_SECTION_RE = re.compile(
    r"(?:^|\n)\s*(?:#+\s*)?\*{0,2}1\.\s*\*{0,2}[^\n]*?(?:تۈرى|Domain)[^\n]*\n.*?(?=\n\s*(?:#+\s*)?\*{0,2}2\.\s*|\Z)",
    re.DOTALL | re.IGNORECASE,
)

# Top-level numbered section header line, e.g. "1. ئومۇمىي بايان:", "**2. ئومومى بايان (Overview)**", "### 3. تېمىلار"
_TOP_SECTION_LINE_RE = re.compile(r"^([ \t]*(?:#+\s*)?\*{0,2})([1-9])\.(\s+)(.*)$")

# Retired top-level section header titles
_RETIRED_HEADER_TITLE_RE = re.compile(
    r"(?:تۈرى\s*\(Domain\)|^\*{0,2}\s*تۈرى\b|\bDomain\b|مەزم[ۇو]ن\s+دائىرىسى|Topic\s+Coverage|تىپىك\s+سوئاللار|Hypothetical\s+Queries|ئاچقۇچلۇق\s+سۆزلەر|\bKeywords\b)",
    re.IGNORECASE,
)

# Legacy combined Entities header
_LEGACY_ENTITIES_HEADER_RE = re.compile(
    r"شەخسلەر[،,]\s*ئورۇنلار[،,]\s*تەشكىلاتلار\s+ۋە\s+ۋەقەلەر",
)

# English parenthetical labels leaked into section / bullet headers
_HEADER_ENGLISH_LABEL_RE = re.compile(
    r"[ \t]*\((?:Overview|Concepts\s*&\s*Themes|Themes|Entities|People|Places|Organizations\s*&\s*Events|Topic\s*Coverage|Hypothetical\s*Queries|Keywords|Domain)\)",
    re.IGNORECASE,
)

# Shared Python / PostgreSQL POSIX ERE patterns identifying the latest 3/4-section analytical summary format
LATEST_SUMMARY_OVERVIEW_HEADER_PATTERN = r"(^|\n)[ \t]*(#+\s*)?\*{0,2}1\.\s*\*{0,2}\s*ئومۇمىي\s+بايان\s*[:：]?\*{0,2}\s*(\n|$)"
LATEST_SUMMARY_DETAILS_HEADER_PATTERN = r"(^|\n)[ \t]*(#+\s*)?\*{0,2}[0-9]+\.\s*\*{0,2}\s*تەپسىلىي\s+مەزمۇنى\s*[:：]?\*{0,2}\s*(\n|$)"
LATEST_SUMMARY_THEMES_HEADER_PATTERN = r"(^|\n)[ \t]*(#+\s*)?\*{0,2}[0-9]+\.\s*\*{0,2}\s*ئاساسلىق\s+(ئىدىيە(لەر)?|ئىدىلەر)\s+ۋە\s+تېمىلار\s*[:：]?\*{0,2}\s*(\n|$)"
LEGACY_SUMMARY_HEADER_PATTERN = (
    r"(^|\n)[ \t]*(#+\s*)?\*{0,2}[0-9]+\.\s*\*{0,2}\s*"
    r"(تۈرى|مەزم[ۇو]ن\s+دائىرىسى|تىپىك\s+سوئاللار|ئاچقۇچلۇق\s+سۆزلەر|ئاساسلىق\s+ئۇقۇم\s+ۋە\s+تېمىلار|شەخسلەر[،,]\s*ئورۇنلار)"
)
LEGACY_SUMMARY_ENGLISH_LABEL_PATTERN = r"\((Domain|Overview|Concepts\s*&\s*Themes|Themes|Entities|People|Places|Organizations\s*&\s*Events|Topic\s*Coverage|Hypothetical\s*Queries|Keywords)\)"

_LATEST_SUMMARY_OVERVIEW_RE = re.compile(LATEST_SUMMARY_OVERVIEW_HEADER_PATTERN)
_LATEST_SUMMARY_DETAILS_RE = re.compile(LATEST_SUMMARY_DETAILS_HEADER_PATTERN)
_LATEST_SUMMARY_THEMES_RE = re.compile(LATEST_SUMMARY_THEMES_HEADER_PATTERN)
_LEGACY_SUMMARY_HEADER_RE = re.compile(LEGACY_SUMMARY_HEADER_PATTERN)
_LEGACY_SUMMARY_ENGLISH_LABEL_RE = re.compile(
    LEGACY_SUMMARY_ENGLISH_LABEL_PATTERN,
    re.IGNORECASE,
)


def is_latest_book_summary_format(summary_text: Optional[str]) -> bool:
    """Return True when `summary_text` already follows the current analytical BOOK_SUMMARY_PROMPT format.

    Requires all three mandatory Uyghur sections (`1. ئومۇمىي بايان`, `2. تەپسىلىي مەزمۇنى`,
    `3. ئاساسلىق ئىدىيە ۋە تېمىلار`, with optional `4. مۇھىم شەخسلەر`) and no legacy/retired
    sections or leaked English parenthetical labels.
    """
    if not isinstance(summary_text, str) or not summary_text.strip():
        return False
    return bool(
        _LATEST_SUMMARY_OVERVIEW_RE.search(summary_text)
        and _LATEST_SUMMARY_DETAILS_RE.search(summary_text)
        and _LATEST_SUMMARY_THEMES_RE.search(summary_text)
        and not _LEGACY_SUMMARY_HEADER_RE.search(summary_text)
        and not _LEGACY_SUMMARY_ENGLISH_LABEL_RE.search(summary_text)
    )


# Sub-bullets inside legacy Entities section for Places & Organizations/Events
_LEGACY_PLACES_ORGS_LINE_RE = re.compile(
    r"^[ \t]*(?:[-*•]\s*)?\*{0,2}(?:ئورۇنلار|تەشكىلاتلار\s+ۋە\s+ۋەقەلەر)\*{0,2}\s*[:：]",
)

# Redundant '- **شەخسلەر:** ' prefix inside legacy Entities section
_LEGACY_PEOPLE_LINE_PREFIX_RE = re.compile(
    r"^[ \t]*(?:[-*•]\s*)?\*{0,2}شەخسلەر\*{0,2}\s*[:：]\*{0,2}[ \t]*",
)

_EMPTY_PEOPLE_VALUE_RE = re.compile(
    r"^(?:[-*•]\s*)?(?:يوق\.?|ئېنىق شەخس يوق\.?|تىلغا ئېلىنمىغان\.?|—|-)$"
)


def strip_domain_section(summary_text: Optional[str]) -> str:
    """Remove legacy '1. تۈرى (Domain)' section from a book summary and renumber 2..9 -> 1..8."""
    if not summary_text or not summary_text.strip():
        return ""

    if not _DOMAIN_SECTION_RE.search(summary_text):
        return summary_text

    cleaned = _DOMAIN_SECTION_RE.sub("\n", summary_text, count=1).strip()
    cleaned = re.sub(
        r"(^|\n)(\s*(?:#+\s*)?\*{0,2})([2-9])\.(\s*)",
        lambda m: f"{m.group(1)}{m.group(2)}{int(m.group(3)) - 1}.{m.group(4)}",
        cleaned,
    )
    return cleaned.strip()


def clean_book_summary(summary_text: Optional[str]) -> str:
    """Deterministic line-by-line sanitizer for legacy and newly generated book summaries:
    - Strips leading LLM indexing preambles before the first numbered section
    - Drops retired sections (Domain, Topic Coverage, Hypothetical Queries, Keywords)
    - Trims legacy Entities section down to People ('مۇھىم شەخسلەر'), dropping Places & Orgs dumps
    - Strips English parenthetical labels like '(Overview)' or '(Concepts & Themes)'
    - Renumbers remaining top-level sections sequentially (1..N)
    """
    if not summary_text or not summary_text.strip():
        return ""

    raw_lines = summary_text.strip().splitlines()

    # Locate the first top-level numbered section
    first_sec_idx: Optional[int] = None
    for idx, line in enumerate(raw_lines):
        if _TOP_SECTION_LINE_RE.match(line):
            first_sec_idx = idx
            break

    # Plain prose summary without numbered sections — return trimmed as-is
    if first_sec_idx is None:
        return summary_text.strip()

    out_lines: List[str] = []

    # Check whether text before Section 1 is indexing meta-preamble
    if first_sec_idx > 0:
        preamble = "\n".join(raw_lines[:first_sec_idx]).strip()
        is_boilerplate = len(preamble) < 350 and (
            preamble.endswith((":", "："))
            or any(
                marker in preamble
                for marker in (
                    *_BOILERPLATE_MARKERS,
                    "تۆۋەندىكىچە",
                    "تۆۋەندىكىدەك",
                    "تۆۋەندىكىسى",
                    "كۇتۇپخانىچى",
                    "كۇتۇپخانا",
                )
            )
        )
        if not is_boilerplate and preamble:
            out_lines.extend(raw_lines[:first_sec_idx])
            out_lines.append("")

    sec_num = 0
    mode = "keep"  # 'keep' | 'skip' | 'entities'
    entities_header_prefix = ""
    entities_header_sep = " "
    entities_header_rest = ""
    entities_body: List[str] = []

    def _flush_entities() -> None:
        nonlocal sec_num, entities_body
        meaningful = [
            ln
            for ln in entities_body
            if ln.strip() and not _EMPTY_PEOPLE_VALUE_RE.match(ln.strip())
        ]
        if meaningful:
            sec_num += 1
            out_lines.append(
                f"{entities_header_prefix}{sec_num}.{entities_header_sep}{entities_header_rest}"
            )
            out_lines.extend(meaningful)
            out_lines.append("")
        entities_body = []

    for line in raw_lines[first_sec_idx:]:
        if re.match(r"^[ \t]*---+[ \t]*$", line):
            continue

        m_top = _TOP_SECTION_LINE_RE.match(line)
        if m_top:
            if mode == "entities":
                _flush_entities()

            prefix, _old_num, sep, rest = m_top.groups()
            clean_rest = _HEADER_ENGLISH_LABEL_RE.sub("", rest).strip()

            if _RETIRED_HEADER_TITLE_RE.search(rest):
                mode = "skip"
                continue

            if _LEGACY_ENTITIES_HEADER_RE.search(clean_rest) or (
                "مۇھىم شەخسلەر" in clean_rest
            ):
                mode = "entities"
                entities_header_prefix = prefix
                entities_header_sep = sep
                entities_header_rest = _LEGACY_ENTITIES_HEADER_RE.sub(
                    "مۇھىم شەخسلەر", clean_rest
                )
                entities_body = []
                continue

            mode = "keep"
            sec_num += 1
            out_lines.append(f"{prefix}{sec_num}.{sep}{clean_rest}")
            continue

        if mode == "skip":
            continue

        clean_line = _HEADER_ENGLISH_LABEL_RE.sub("", line)
        if mode == "entities":
            if _LEGACY_PLACES_ORGS_LINE_RE.match(clean_line):
                continue
            clean_line = _LEGACY_PEOPLE_LINE_PREFIX_RE.sub("", clean_line)
            if clean_line.strip():
                entities_body.append(clean_line)
        else:
            out_lines.append(clean_line)

    if mode == "entities":
        _flush_entities()

    result = re.sub(r"\n{3,}", "\n\n", "\n".join(out_lines)).strip()
    return result or summary_text.strip()


# Short conversational follow-up or generic prompts to deprioritize in AI Trending cards
_GENERIC_QUESTION_PREFIXES = (
    "رەھمەت",
    "داۋاملىق سۆزلەڭ",
    "يەنە بارمۇ",
    "بۇ سۆزنى",
)


def _strip_markdown(text_val: str) -> str:
    cleaned = re.sub(r"\*\*([^*]+)\*\*", r"\1", text_val)
    cleaned = re.sub(r"^#{1,6}\s+", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"^\s*[-*•]\s+", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _truncate_clean(text_val: str, max_chars: int) -> str:
    if len(text_val) <= max_chars:
        return text_val
    cut = text_val[:max_chars].rsplit(" ", 1)[0].strip()
    return f"{cut or text_val[:max_chars]}…"


def extract_book_synopsis(summary_text: Optional[str], max_chars: int = 560) -> str:
    """Extract a clean editorial blurb from a structured or plain BookSummary."""
    if not summary_text or not summary_text.strip():
        return ""

    # 1. Prefer structured section "2. ئومۇمى بايان (Overview):"
    match = _OVERVIEW_SECTION_RE.search(summary_text)
    if match:
        candidate = _strip_markdown(match.group(1))
        if candidate:
            return _truncate_clean(candidate, max_chars)

    # 2. Fallback: pick first substantive paragraph that is not indexing boilerplate or pipe-delimited domain tags
    skip_next_domain_line = False
    for raw_line in summary_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if re.match(r"^(?:#+\s*)?\*{0,2}1\.\s*", line) and any(
            marker in line for marker in ("تۈرى", "Domain")
        ):
            skip_next_domain_line = True
            continue
        if skip_next_domain_line:
            skip_next_domain_line = False
            if "|" in line or len(line) < 90:
                continue
        if line.count("|") >= 2:
            continue
        if re.match(r"^(?:#+\s*)?\*{0,2}\d+\.\s*", line) and ":" in line:
            parts = line.split(":", 1)
            if any(marker in parts[0] for marker in _BOILERPLATE_MARKERS):
                continue
            remainder = _strip_markdown(parts[1])
            if len(remainder) >= 30 and not any(
                m in remainder for m in _BOILERPLATE_MARKERS
            ):
                return _truncate_clean(remainder, max_chars)
            continue
        if any(marker in line for marker in _BOILERPLATE_MARKERS):
            continue
        cleaned = _strip_markdown(line)
        if len(cleaned) >= 24:
            return _truncate_clean(cleaned, max_chars)

    return ""


def serialize_showcase_book(
    b: BookDB,
    *,
    summary_ids: set[str],
) -> BookSchema:
    """Serialize a SQLAlchemy Book ORM model into the API Book schema."""
    last_error_obj = None
    if b.last_error:
        if isinstance(b.last_error, str):
            try:
                last_error_obj = json.loads(b.last_error)
            except Exception:
                last_error_obj = None
        else:
            last_error_obj = b.last_error

    cover_url = None
    if b.cover_url:
        pub_url = storage.get_public_url(b.cover_url)
        if b.last_updated:
            cover_url = f"{pub_url}?v={int(b.last_updated.timestamp())}"
        else:
            cover_url = pub_url

    bid = str(b.id)
    return BookSchema.model_validate(
        {
            "id": bid,
            "content_hash": b.content_hash,
            "title": b.title,
            "title_en": getattr(b, "title_en", None),
            "author": b.author or "",
            "author_en": getattr(b, "author_en", None),
            "volume": b.volume,
            "total_pages": b.total_pages or 0,
            "content_page_offset": getattr(b, "content_page_offset", 0) or 0,
            "pages": [],
            "status": b.status,
            "pipeline_step": b.pipeline_step,
            "upload_date": b.upload_date,
            "last_updated": b.last_updated,
            "cover_url": cover_url,
            "visibility": b.visibility or "public",
            "categories": normalize_categories(b.categories),
            "last_error": last_error_obj,
            "read_count": b.read_count or 0,
            "file_name": b.file_name,
            "file_type": b.file_type,
            "ocr_version": getattr(b, "ocr_version", None),
            "pipeline_stats": {},
            "has_summary": bid in summary_ids,
            "has_graph": getattr(b, "graph_milestone", "idle") == "complete",
            "ocr_milestone": getattr(b, "ocr_milestone", "idle") or "idle",
            "structure_milestone": getattr(b, "structure_milestone", "idle") or "idle",
            "chunking_milestone": getattr(b, "chunking_milestone", "idle") or "idle",
            "embedding_milestone": getattr(b, "embedding_milestone", "idle") or "idle",
            "spell_check_milestone": getattr(b, "spell_check_milestone", "idle")
            or "idle",
            "auto_correct_milestone": getattr(b, "auto_correct_milestone", "idle")
            or "idle",
        }
    )


def _is_substantive_question(q: str) -> bool:
    stripped = q.strip()
    if len(stripped) < 10:
        return False
    return not any(stripped.startswith(prefix) for prefix in _GENERIC_QUESTION_PREFIXES)


SPOTLIGHT_MAX_SLIDES = 5
SPOTLIGHT_POOL_SIZE_PER_CATEGORY = 25
SPOTLIGHT_MIN_TIER_POOL = 5
_EXCLUDED_SHELF_CATEGORIES = {"تور كىتاب"}
_SPOTLIGHT_BLOCKED_CATEGORIES = {"جىنسىيەت"}


def _is_spotlight_blocked(categories: Optional[Sequence[object]]) -> bool:
    """Return True if a book belongs to any category banned from the spotlight carousel."""
    return bool(
        _SPOTLIGHT_BLOCKED_CATEGORIES.intersection(normalize_categories(categories))
    )


def parse_spotlight_categories(raw_value: Optional[str]) -> List[str]:
    """Parse sys_library_spotlight_categories config (JSON list or comma/newline separated)."""
    if not raw_value or not isinstance(raw_value, str):
        return []
    trimmed = raw_value.strip()
    if not trimmed:
        return []
    try:
        parsed = json.loads(trimmed)
        if isinstance(parsed, list):
            return normalize_categories(parsed)
    except Exception:
        pass
    parts = re.split(r"[,،\n]+", trimmed)
    return normalize_categories(parts)


def _spotlight_work_key(book: BookSchema) -> tuple[str, str]:
    return ((book.title or "").strip(), (book.author or "").strip())


def sample_featured_from_pools(
    featured_pools: Sequence[Sequence[FeaturedBookSpotlight]],
    *,
    fallback_pool: Sequence[FeaturedBookSpotlight] = (),
    target_count: int = SPOTLIGHT_MAX_SLIDES,
    rng: Optional[random.Random] = None,
) -> List[FeaturedBookSpotlight]:
    """Sample one random spotlight book per category pool without duplicating works.

    Processes smaller pools first so constrained categories aren't starved by
    multi-category books, pads from `fallback_pool` if fewer than `target_count`
    categories exist, and shuffles the final order so the opening slide varies.
    """
    picker = rng or random
    picked: List[FeaturedBookSpotlight] = []
    used_ids: set[str] = set()
    used_works: set[tuple[str, str]] = set()

    ordered_pools = sorted(
        (list(pool) for pool in featured_pools if pool),
        key=len,
    )

    for pool in ordered_pools:
        available = [
            item
            for item in pool
            if item.book.id not in used_ids
            and _spotlight_work_key(item.book) not in used_works
            and not _is_spotlight_blocked(item.book.categories)
        ]
        if not available:
            continue
        chosen = picker.choice(available)
        picked.append(chosen)
        used_ids.add(chosen.book.id)
        used_works.add(_spotlight_work_key(chosen.book))
        if len(picked) >= target_count:
            break

    if len(picked) < target_count and fallback_pool:
        remaining = [
            item
            for item in fallback_pool
            if item.book.id not in used_ids
            and _spotlight_work_key(item.book) not in used_works
            and not _is_spotlight_blocked(item.book.categories)
        ]
        if remaining:
            picker.shuffle(remaining)
            for item in remaining:
                wk = _spotlight_work_key(item.book)
                if item.book.id in used_ids or wk in used_works:
                    continue
                picked.append(item)
                used_ids.add(item.book.id)
                used_works.add(wk)
                if len(picked) >= target_count:
                    break

    if len(picked) > 1:
        picker.shuffle(picked)

    return picked


def _select_work_representatives(
    books: Sequence[BookDB],
    summary_ids: set[str],
) -> List[BookDB]:
    """Keep one representative BookDB per distinct (title, author) work."""
    best_by_work: Dict[tuple[str, str], BookDB] = {}

    def _rep_rank(b: BookDB):
        has_sum = str(b.id) in summary_ids
        has_cov = bool(b.cover_url)
        vol = b.volume if b.volume is not None else 0
        return (
            0 if (has_sum and has_cov) else (1 if has_sum else (2 if has_cov else 3)),
            0 if vol in (0, 1) else 1,
            vol,
            -(b.read_count or 0),
        )

    for b in books:
        wk = ((b.title or "").strip(), (b.author or "").strip())
        prev = best_by_work.get(wk)
        if prev is None or _rep_rank(b) < _rep_rank(prev):
            best_by_work[wk] = b

    return list(best_by_work.values())


def _build_quality_pool(
    books: Sequence[BookDB],
    summary_ids: set[str],
    *,
    max_pool: int = SPOTLIGHT_POOL_SIZE_PER_CATEGORY,
    min_tier_pool: int = SPOTLIGHT_MIN_TIER_POOL,
    rng: Optional[random.Random] = None,
) -> List[BookDB]:
    """Build a diverse quality-tiered candidate pool of distinct works."""
    picker = rng or random
    eligible_books = [b for b in books if not _is_spotlight_blocked(b.categories)]
    reps = _select_work_representatives(eligible_books, summary_ids)

    tiers: List[List[BookDB]] = [[], [], [], []]
    for b in reps:
        has_sum = str(b.id) in summary_ids
        has_cov = bool(b.cover_url)
        if has_sum and has_cov:
            tiers[0].append(b)
        elif has_sum:
            tiers[1].append(b)
        elif has_cov:
            tiers[2].append(b)
        else:
            tiers[3].append(b)

    pool: List[BookDB] = []
    for tier in tiers:
        if not tier:
            continue
        if len(pool) >= min_tier_pool:
            break
        remaining_slots = max_pool - len(pool)
        if remaining_slots <= 0:
            break
        if len(tier) > remaining_slots:
            pool.extend(picker.sample(tier, remaining_slots))
        else:
            pool.extend(tier)

    return pool


def sample_personalized_featured(
    category_pools: Dict[str, Sequence[FeaturedBookSpotlight]],
    *,
    user_categories: Sequence[str] = (),
    exclude_book_ids: Optional[set[str]] = None,
    default_categories: Sequence[str] = (),
    fallback_pool: Sequence[FeaturedBookSpotlight] = (),
    target_count: int = SPOTLIGHT_MAX_SLIDES,
    rng: Optional[random.Random] = None,
) -> List[FeaturedBookSpotlight]:
    """Sample spotlight books personalized to a user's recently read categories.

    - If `user_categories` has unread candidates in `category_pools`, fills up to
      `target_count` slides round-robin across those categories while excluding
      `exclude_book_ids` and avoiding duplicate works.
    - If `user_categories` is empty (guest / no history), falls back to one
      random book per category in `default_categories` (admin-selected or top 5).
    - If a user's recent categories don't have enough unread books to reach
      `target_count`, tops up remaining slots from `default_categories` / `fallback_pool`.
    """
    picker = rng or random
    excluded = exclude_book_ids or set()

    # 1. Check for eligible user-personalized category pools (ordered by recency, up to target_count)
    user_cat_lists: List[List[FeaturedBookSpotlight]] = []
    seen_user_cats: set[str] = set()
    for cat in user_categories:
        if cat in seen_user_cats or cat in _SPOTLIGHT_BLOCKED_CATEGORIES:
            continue
        seen_user_cats.add(cat)
        candidates = [
            item
            for item in category_pools.get(cat, ())
            if item.book.id not in excluded
            and not _is_spotlight_blocked(item.book.categories)
        ]
        if candidates:
            picker.shuffle(candidates)
            user_cat_lists.append(candidates)
        if len(user_cat_lists) >= target_count:
            break

    if not user_cat_lists:
        # Guest or empty/exhausted reading history -> default admin/top categories
        default_pools = [
            [
                item
                for item in category_pools.get(cat, ())
                if item.book.id not in excluded
            ]
            for cat in default_categories
            if category_pools.get(cat)
        ]
        filtered_fallback = [
            item for item in fallback_pool if item.book.id not in excluded
        ]
        # If excluding read books wiped out everything, allow read books as last resort
        if not any(default_pools) and not filtered_fallback:
            default_pools = [
                list(category_pools[cat])
                for cat in default_categories
                if category_pools.get(cat)
            ]
            filtered_fallback = list(fallback_pool)
        return sample_featured_from_pools(
            default_pools,
            fallback_pool=filtered_fallback,
            target_count=target_count,
            rng=picker,
        )

    # 2. Round-robin across the user's recent categories until target_count or exhausted
    picked: List[FeaturedBookSpotlight] = []
    used_ids: set[str] = set(excluded)
    used_works: set[tuple[str, str]] = set()

    while len(picked) < target_count:
        progressed = False
        for candidates in user_cat_lists:
            if len(picked) >= target_count:
                break
            while candidates:
                candidate = candidates.pop()
                wk = _spotlight_work_key(candidate.book)
                if candidate.book.id in used_ids or wk in used_works:
                    continue
                picked.append(candidate)
                used_ids.add(candidate.book.id)
                used_works.add(wk)
                progressed = True
                break
        if not progressed:
            break

    # 3. Top up if user's recent categories had fewer than target_count unread works
    if len(picked) < target_count:
        topup_pools = [
            [
                item
                for item in category_pools.get(cat, ())
                if item.book.id not in used_ids
                and _spotlight_work_key(item.book) not in used_works
            ]
            for cat in default_categories
            if category_pools.get(cat)
        ]
        extra = sample_featured_from_pools(
            topup_pools,
            fallback_pool=[
                item
                for item in fallback_pool
                if item.book.id not in used_ids
                and _spotlight_work_key(item.book) not in used_works
            ],
            target_count=target_count - len(picked),
            rng=picker,
        )
        for item in extra:
            wk = _spotlight_work_key(item.book)
            if item.book.id in used_ids or wk in used_works:
                continue
            picked.append(item)
            used_ids.add(item.book.id)
            used_works.add(wk)

    if len(picked) > 1:
        picker.shuffle(picked)

    return picked


async def get_user_recent_reading_context(
    session: AsyncSession,
    user_id: str,
    *,
    recent_category_books: int = 15,
    history_limit: int = 200,
) -> Tuple[List[str], set[str]]:
    """Return (recent_categories, read_book_ids) for a logged-in user.

    - `read_book_ids`: all books in the user's recent reading progress (up to `history_limit`)
      so they can be excluded from spotlight recommendations.
    - `recent_categories`: normalized categories from the user's most recently read books,
      ordered by recency (excluding `_EXCLUDED_SHELF_CATEGORIES`).
    """
    stmt = (
        select(ReadingProgress.book_id, BookDB.categories)
        .join(BookDB, BookDB.id == ReadingProgress.book_id)
        .where(ReadingProgress.user_id == user_id)
        .order_by(ReadingProgress.updated_at.desc())
        .limit(history_limit)
    )
    res = await session.execute(stmt)
    rows = res.fetchall()

    read_book_ids: set[str] = set()
    recent_categories: List[str] = []
    seen_cats: set[str] = set()

    for idx, (book_id, raw_cats) in enumerate(rows):
        if book_id:
            read_book_ids.add(str(book_id))
        if idx < recent_category_books and raw_cats:
            for cat in normalize_categories(raw_cats):
                if (
                    cat in _EXCLUDED_SHELF_CATEGORIES
                    or cat in _SPOTLIGHT_BLOCKED_CATEGORIES
                    or cat in seen_cats
                ):
                    continue
                seen_cats.add(cat)
                recent_categories.append(cat)

    return recent_categories, read_book_ids


async def build_library_showcase_with_pools(
    session: AsyncSession,
    *,
    is_staff: bool = False,
    spotlight_categories: Optional[Sequence[str]] = None,
    user_categories: Optional[Sequence[str]] = None,
    exclude_book_ids: Optional[set[str]] = None,
    rng: Optional[random.Random] = None,
) -> Tuple[
    LibraryShowcaseResponse,
    Dict[str, List[FeaturedBookSpotlight]],
    List[str],
    List[FeaturedBookSpotlight],
]:
    """Build the Library showcase response along with per-category spotlight pools.

    Returns `(showcase, category_pools, default_categories, fallback_pool)`.
    Caching `category_pools` in Redis lets every page load sample fresh
    personalized (or default-category) spotlight books in O(1) without heavy DB queries.
    """
    ready_conditions = [BookDB.status == "ready"]
    if not is_staff:
        ready_conditions.append(
            or_(BookDB.visibility == "public", BookDB.visibility.is_(None))
        )

    # 1. Total counts (matching GET /api/books/ count semantics)
    if is_staff:
        count_stmt = select(
            func.count(BookDB.id).label("total"),
            func.count(
                case(
                    (
                        and_(
                            BookDB.status == "ready",
                            or_(
                                BookDB.visibility == "public",
                                BookDB.visibility.is_(None),
                            ),
                        ),
                        1,
                    )
                )
            ).label("total_ready"),
        )
    else:
        count_stmt = select(
            func.count(BookDB.id).label("total"),
            func.count(BookDB.id).label("total_ready"),
        ).where(and_(*ready_conditions))

    count_res = await session.execute(count_stmt)
    count_row = count_res.fetchone()
    total_books = int(count_row.total or 0) if count_row else 0
    total_ready = int(count_row.total_ready or 0) if count_row else 0

    # 2. Fetch ready books metadata (lightweight: excludes pages/chunks/embeddings)
    books_stmt = select(BookDB).where(and_(*ready_conditions))
    books_res = await session.execute(books_stmt)
    all_ready_books: List[BookDB] = list(books_res.scalars().all())

    if not all_ready_books:
        return (
            LibraryShowcaseResponse(
                total_books=total_books,
                total_ready=total_ready,
            ),
            {},
            [],
            [],
        )

    books_by_id: Dict[str, BookDB] = {str(b.id): b for b in all_ready_books}

    # 3. Summaries lookup (ids + text for top candidates)
    sum_ids_res = await session.execute(
        select(BookSummary.book_id).where(
            BookSummary.book_id.in_(list(books_by_id.keys()))
        )
    )
    summary_ids: set[str] = {str(r[0]) for r in sum_ids_res.fetchall()}

    # 4. Compute normalized Category counts & Category shelves in-memory (zero N+1 SQL!)
    category_counter: Counter[str] = Counter()
    books_by_category: Dict[str, List[BookDB]] = defaultdict(list)
    for b in all_ready_books:
        for cat in normalize_categories(b.categories):
            category_counter[cat] += 1
            books_by_category[cat].append(b)

    sorted_categories = sorted(category_counter.items(), key=lambda kv: (-kv[1], kv[0]))
    categories_out = [
        LibraryCategoryCount(name=name, count=cnt) for name, cnt in sorted_categories
    ]

    # Sort helper functions
    def _popularity_key(b: BookDB):
        ts = b.upload_date.timestamp() if b.upload_date else 0.0
        return (-(b.read_count or 0), -ts, b.title or "", b.volume or 0)

    def _recency_key(b: BookDB):
        ts = b.upload_date.timestamp() if b.upload_date else 0.0
        return (-ts, b.title or "", b.volume or 0)

    # 5. Most Viewed (Top 10) & Recently Added (14) & Quick Reads (<= 200 pages)
    most_viewed_objs = sorted(all_ready_books, key=_popularity_key)[:10]

    # Group multi-volume series arrivals together for Recently Added
    series_latest_ts: Dict[tuple[str, str], float] = defaultdict(float)
    for b in all_ready_books:
        key = ((b.title or "").strip(), (b.author or "").strip())
        ts = b.upload_date.timestamp() if b.upload_date else 0.0
        if ts > series_latest_ts[key]:
            series_latest_ts[key] = ts

    recently_added_objs = sorted(
        all_ready_books,
        key=lambda b: (
            -series_latest_ts[((b.title or "").strip(), (b.author or "").strip())],
            b.title or "",
            b.volume if b.volume is not None else -1,
        ),
    )[:14]

    quick_reads_objs = sorted(
        [
            b
            for b in all_ready_books
            if (b.total_pages or 0) > 0 and (b.total_pages or 0) <= 200
        ],
        key=_popularity_key,
    )[:12]

    # 6. Trending in Zerekchaq AI (from rag_evaluations)
    eval_stmt = (
        select(
            RAGEvaluation.id,
            RAGEvaluation.book_id,
            RAGEvaluation.question,
            RAGEvaluation.is_first_turn,
            RAGEvaluation.faithfulness_score,
            RAGEvaluation.show_on_homepage,
            RAGEvaluation.ts,
            (func.length(func.coalesce(func.trim(RAGEvaluation.answer), "")) > 0).label(
                "has_answer"
            ),
        )
        .where(
            RAGEvaluation.book_id.is_not(None),
            RAGEvaluation.book_id.in_(list(books_by_id.keys())),
            func.length(func.trim(RAGEvaluation.question)) >= 8,
        )
        .order_by(RAGEvaluation.ts.desc())
        .limit(500)
    )
    eval_res = await session.execute(eval_stmt)
    eval_rows = eval_res.fetchall()

    eval_counts: Counter[str] = Counter()
    best_eval_by_book: Dict[str, tuple[int, str, Optional[int]]] = {}
    latest_ts_by_book: Dict[str, float] = {}

    for row in eval_rows:
        bid = str(row.book_id)
        q_text = (row.question or "").strip()
        if not q_text:
            continue
        eval_counts[bid] += 1
        row_ts = row.ts.timestamp() if row.ts else 0.0
        if row_ts > latest_ts_by_book.get(bid, 0.0):
            latest_ts_by_book[bid] = row_ts

        # Score question quality so substantive, faithful first-turn prompts with stored answers win
        has_answer = bool(getattr(row, "has_answer", False))
        quality = 0
        if has_answer:
            quality += 10
        if getattr(row, "show_on_homepage", False):
            quality += 4
        if _is_substantive_question(q_text):
            quality += 3
        if row.is_first_turn:
            quality += 2
        if (row.faithfulness_score or 0.0) >= 0.8:
            quality += 2
        if len(q_text) >= 18:
            quality += 1

        prev = best_eval_by_book.get(bid)
        if prev is None or quality > prev[0]:
            best_eval_by_book[bid] = (quality, q_text, row.id if has_answer else None)

    trending_book_ids = sorted(
        best_eval_by_book.keys(),
        key=lambda bid: (-eval_counts[bid], -latest_ts_by_book.get(bid, 0.0)),
    )[:10]

    # 7. Featured Spotlight pools: build quality-tiered pools for ALL categories so
    #    both personalized (reading-history) and default (admin/top-5) sampling work from cache.
    configured_cats = [
        cat
        for cat in normalize_categories(spotlight_categories)
        if cat not in _SPOTLIGHT_BLOCKED_CATEGORIES
    ]
    default_spotlight_cats = [
        cat for cat in configured_cats if books_by_category.get(cat)
    ][:SPOTLIGHT_MAX_SLIDES]
    using_configured_cats = bool(default_spotlight_cats)

    if not default_spotlight_cats:
        default_spotlight_cats = [
            cat
            for cat, _ in sorted_categories
            if cat not in _EXCLUDED_SHELF_CATEGORIES
            and cat not in _SPOTLIGHT_BLOCKED_CATEGORIES
            and books_by_category.get(cat)
        ][:SPOTLIGHT_MAX_SLIDES]
    if not default_spotlight_cats:
        default_spotlight_cats = [
            cat
            for cat, _ in sorted_categories
            if cat not in _SPOTLIGHT_BLOCKED_CATEGORIES and books_by_category.get(cat)
        ][:SPOTLIGHT_MAX_SLIDES]

    raw_category_pools: Dict[str, List[BookDB]] = {}
    for cat_name, cat_books in books_by_category.items():
        if cat_name in _SPOTLIGHT_BLOCKED_CATEGORIES:
            continue
        if (
            cat_name in _EXCLUDED_SHELF_CATEGORIES
            and cat_name not in default_spotlight_cats
        ):
            continue
        pool = _build_quality_pool(
            cat_books,
            summary_ids,
            max_pool=SPOTLIGHT_POOL_SIZE_PER_CATEGORY,
            min_tier_pool=SPOTLIGHT_MIN_TIER_POOL,
            rng=rng,
        )
        if pool:
            raw_category_pools[cat_name] = pool

    raw_fallback_pool: List[BookDB] = []
    if not using_configured_cats and len(default_spotlight_cats) < SPOTLIGHT_MAX_SLIDES:
        raw_fallback_pool = _build_quality_pool(
            all_ready_books,
            summary_ids,
            max_pool=SPOTLIGHT_POOL_SIZE_PER_CATEGORY,
            min_tier_pool=SPOTLIGHT_MAX_SLIDES,
            rng=rng,
        )

    # Fetch summary text ONLY for the unique candidate books across all pools
    pool_book_ids = list(
        {
            str(b.id)
            for pool in (*raw_category_pools.values(), raw_fallback_pool)
            for b in pool
        }
    )
    featured_summaries: Dict[str, str] = {}
    featured_summaries_en: Dict[str, str] = {}
    if pool_book_ids:
        f_sum_res = await session.execute(
            select(
                BookSummary.book_id, BookSummary.summary, BookSummary.summary_en
            ).where(BookSummary.book_id.in_(pool_book_ids))
        )
        for row in f_sum_res.fetchall():
            bid = str(row[0])
            featured_summaries[bid] = row[1] or ""
            if len(row) > 2 and row[2]:
                featured_summaries_en[bid] = row[2]

    # 8. Curated Collections: Multi-Volume Sets & Prolific Authors
    collections_out: List[CuratedCollectionItem] = []
    by_work: Dict[tuple[str, str], List[BookDB]] = defaultdict(list)
    by_author: Dict[str, List[BookDB]] = defaultdict(list)

    for b in all_ready_books:
        t_clean = (b.title or "").strip()
        a_clean = (b.author or "").strip()
        if t_clean and b.volume is not None:
            by_work[(t_clean, a_clean)].append(b)
        if a_clean and a_clean.lower() != "unknown author":
            by_author[a_clean].append(b)

    multi_vol_groups = [
        (wk, sorted(vols, key=lambda x: (x.volume if x.volume is not None else 9999)))
        for wk, vols in by_work.items()
        if len(vols) >= 2
    ]
    multi_vol_groups.sort(
        key=lambda item: (-sum(v.read_count or 0 for v in item[1]), -len(item[1]))
    )

    for (title_str, author_str), vols in multi_vol_groups[:4]:
        col_hash = hashlib.md5(
            f"series:{title_str}:{author_str}".encode(), usedforsecurity=False
        ).hexdigest()[:10]
        collections_out.append(
            CuratedCollectionItem(
                id=f"series-{col_hash}",
                kind="series",
                title=title_str,
                subtitle=author_str,
                filter_query=title_str,
                total_count=len(vols),
                preview_books=[
                    serialize_showcase_book(v, summary_ids=summary_ids)
                    for v in vols[:3]
                ],
            )
        )

    author_groups = []
    for author_str, abooks in by_author.items():
        distinct_titles = {(x.title or "").strip() for x in abooks if x.title}
        if len(distinct_titles) >= 3:
            author_groups.append((author_str, sorted(abooks, key=_popularity_key)))
    author_groups.sort(
        key=lambda item: (-sum(v.read_count or 0 for v in item[1]), -len(item[1]))
    )

    for author_str, abooks in author_groups[:4]:
        # Pick distinct titles for the 3-book preview stack
        preview: List[BookDB] = []
        used_titles: set[str] = set()
        for ab in abooks:
            tk = (ab.title or "").strip()
            if tk not in used_titles:
                used_titles.add(tk)
                preview.append(ab)
            if len(preview) >= 3:
                break
        col_hash = hashlib.md5(
            f"author:{author_str}".encode(), usedforsecurity=False
        ).hexdigest()[:10]
        sample_cats = normalize_categories(
            [c for ab in preview for c in (ab.categories or [])]
        )[:3]
        collections_out.append(
            CuratedCollectionItem(
                id=f"author-{col_hash}",
                kind="author",
                title=author_str,
                subtitle=" • ".join(sample_cats),
                filter_query=author_str,
                total_count=len(abooks),
                preview_books=[
                    serialize_showcase_book(v, summary_ids=summary_ids) for v in preview
                ],
            )
        )

    # 9. Category Swimlanes (top 6 categories with >= 3 books, excluding script-only tag 'تور كىتاب')
    category_rows_out: List[CategoryShelfRow] = []
    for cat_name, cat_cnt in sorted_categories:
        if cat_cnt < 3 or cat_name in _EXCLUDED_SHELF_CATEGORIES:
            continue
        cat_books_sorted = sorted(books_by_category[cat_name], key=_popularity_key)[:12]
        category_rows_out.append(
            CategoryShelfRow(
                category=cat_name,
                total_count=cat_cnt,
                books=[
                    serialize_showcase_book(cb, summary_ids=summary_ids)
                    for cb in cat_books_sorted
                ],
            )
        )
        if len(category_rows_out) >= 6:
            break

    # 10. Assemble Featured pools & sample initial Featured + Trending items
    spotlight_by_id: Dict[str, FeaturedBookSpotlight] = {}

    def _to_spotlight(fb: BookDB) -> FeaturedBookSpotlight:
        bid = str(fb.id)
        cached_item = spotlight_by_id.get(bid)
        if cached_item is not None:
            return cached_item
        item = FeaturedBookSpotlight(
            book=serialize_showcase_book(fb, summary_ids=summary_ids),
            synopsis=extract_book_synopsis(featured_summaries.get(bid)),
            synopsis_en=extract_book_synopsis(featured_summaries_en.get(bid)) or None,
            sample_question=(
                best_eval_by_book[bid][1] if bid in best_eval_by_book else None
            ),
            sample_eval_id=(
                best_eval_by_book[bid][2] if bid in best_eval_by_book else None
            ),
        )
        spotlight_by_id[bid] = item
        return item

    category_pools_out: Dict[str, List[FeaturedBookSpotlight]] = {
        cat: [_to_spotlight(fb) for fb in pool]
        for cat, pool in raw_category_pools.items()
        if pool
    }
    fallback_pool_out: List[FeaturedBookSpotlight] = [
        _to_spotlight(fb) for fb in raw_fallback_pool
    ]
    featured_out = sample_personalized_featured(
        category_pools_out,
        user_categories=user_categories or (),
        exclude_book_ids=exclude_book_ids,
        default_categories=default_spotlight_cats,
        fallback_pool=fallback_pool_out,
        target_count=SPOTLIGHT_MAX_SLIDES,
        rng=rng,
    )

    trending_out = [
        AiTrendingBookItem(
            book=serialize_showcase_book(books_by_id[bid], summary_ids=summary_ids),
            question=best_eval_by_book[bid][1],
            question_count=eval_counts[bid],
            eval_id=best_eval_by_book[bid][2],
        )
        for bid in trending_book_ids
        if bid in books_by_id
    ]

    showcase_response = LibraryShowcaseResponse(
        total_books=total_books,
        total_ready=total_ready,
        categories=categories_out,
        featured=featured_out,
        most_viewed=[
            serialize_showcase_book(b, summary_ids=summary_ids)
            for b in most_viewed_objs
        ],
        recently_added=[
            serialize_showcase_book(b, summary_ids=summary_ids)
            for b in recently_added_objs
        ],
        trending_in_ai=trending_out,
        collections=collections_out,
        category_rows=category_rows_out,
        quick_reads=[
            serialize_showcase_book(b, summary_ids=summary_ids)
            for b in quick_reads_objs
        ],
    )
    return (
        showcase_response,
        category_pools_out,
        default_spotlight_cats,
        fallback_pool_out,
    )


async def build_library_showcase(
    session: AsyncSession,
    *,
    is_staff: bool = False,
    spotlight_categories: Optional[Sequence[str]] = None,
    user_categories: Optional[Sequence[str]] = None,
    exclude_book_ids: Optional[set[str]] = None,
    rng: Optional[random.Random] = None,
) -> LibraryShowcaseResponse:
    """Build the full Netflix-style Library showcase response."""
    showcase, _, _, _ = await build_library_showcase_with_pools(
        session,
        is_staff=is_staff,
        spotlight_categories=spotlight_categories,
        user_categories=user_categories,
        exclude_book_ids=exclude_book_ids,
        rng=rng,
    )
    return showcase
