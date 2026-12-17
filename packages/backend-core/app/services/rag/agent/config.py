"""Agent configuration constants — single source of truth for numeric limits."""

# ── ReAct loop ────────────────────────────────────────────────────────────────
AGENT_MAX_STEPS = 6  # maximum ReAct iterations per round
AGENT_ENOUGH_CHUNKS = 8  # early-exit: stop once this many chunks are collected
AGENT_MAX_CONTEXT_CHUNKS = (
    25  # default fallback cap; primary source is system_configs 'rag_vector_top_k'
)

# ── Context grading (grade_context node) ─────────────────────────────────────
GRADE_RELATIVE_THRESHOLD = 0.85  # keep chunks scoring >= top_score × this value
MIN_CHUNKS_AFTER_GRADING = 3  # never filter below this many chunks
CHUNK_RESULT_TOOLS = frozenset({"search_chunks", "search_keyword_phrase"})


# ── LLM reranker (reranker.py) ────────────────────────────────────────────────
# Caps the deduped candidate set sent to the reranker LLM call, protecting
# prompt size/cost against a turn where the agent calls search_chunks many times.
RERANK_MAX_INPUT_CHUNKS = 50
# Truncates each candidate's body preview inside the reranker prompt (the
# winning Documents returned to AnswerAgent retain their full untruncated text).
# Set above p99 chunk length (1,500 chars) so normal chunks are never blinded in
# their second half, while still capping multi-thousand-char full-page keyword hits.
RERANK_MAX_CANDIDATE_CHARS = 1600
# Default cap on final reranked/graded chunks passed into KitabimAnswerAgent
# (decoupled from rag_vector_top_k=25 so vector search keeps broad recall while
# AnswerAgent only reads the highest-value passages).
ANSWER_MAX_CONTEXT_CHUNKS_DEFAULT = 10

# ── Context-switch detection ──────────────────────────────────────────────────
# When the LLM reuses context_book_ids from the previous answer and the top
# similarity score is below this threshold, the search is transparently broadened
# to all books. Prevents stale context from poisoning topic-switch queries.
# Calibrated from observed scores: good match ≈ 0.65+, topic mismatch < 0.50.
CONTEXT_SWITCH_SCORE_THRESHOLD = 0.55

# ── Reader-mode sister-volume fallback ───────────────────────────────────────
# Reader chat searches the open volume; this many of the best chunks from the
# work's other volumes (same title+author) ride along so an answer that lives
# in another volume can still be found. No score trigger: the open volume can
# score well on a character's name without holding the event asked about.
READER_SISTER_VOLUME_CHUNKS = 5

# ── One-word title filter (find_books_by_title) ───────────────────────────────
# A one-word title matched by a multi-word question is dropped only when the
# word is an everyday word: it appears in at least this share of the books that
# have page text. Measured 2026-10-13 on 633 books: everyday words sit at
# 30-100% (ھايات, ئۇيغۇرلار, گۇگۇم), distinctive titles at 0-20%
# (قۇتادغۇبىلىك 14%, بابۇرنامە 7%).
SINGLE_WORD_TITLE_MAX_BOOK_SHARE = 0.25
