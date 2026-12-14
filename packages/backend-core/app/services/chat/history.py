"""Helper utilities for formatting conversation message history"""

from __future__ import annotations

import re
from typing import List
from app.db.models import ConversationMessage

MAX_HISTORY_USER_CHARS = 600
MAX_HISTORY_ASSISTANT_CHARS = 450


def _truncate_history_text(text: str, max_chars: int) -> str:
    cleaned = re.sub(r"\n{3,}", "\n\n", (text or "").strip())
    if max_chars > 0 and len(cleaned) > max_chars:
        return cleaned[:max_chars].rstrip() + "..."
    return cleaned


def format_history_for_analysis(
    messages: List[ConversationMessage],
    *,
    max_user_chars: int = MAX_HISTORY_USER_CHARS,
    max_assistant_chars: int = MAX_HISTORY_ASSISTANT_CHARS,
) -> str:
    """Format recent turns into a bounded text block for query analysis and continuity."""
    if not messages:
        return ""

    formatted_turns = []
    for msg in messages:
        is_user = msg.role == "user"
        role_label = "User" if is_user else "Assistant"
        cap = max_user_chars if is_user else max_assistant_chars
        snippet = _truncate_history_text(msg.content or "", cap)
        formatted_turns.append(f"{role_label}: {snippet}")

    return "\n".join(formatted_turns)
