"""Shared best-effort LLM call wrapper for activity modules.

Every call is wrapped so a failure (server not running, timeout, malformed
response) degrades to None rather than raising -- callers treat None as
"LLM unavailable this turn" and fall back to a canned message, matching the
project's established pattern for optional external services (Teikr,
TTS).
"""

from typing import Any, Optional, Tuple
from lib.logging_setup import get_logger
from lib.translations import _

logger = get_logger(__name__)


def ask_llm(
    llm: Any,
    query: str,
    system_prompt: Optional[str] = None,
    context: Any = None,
) -> Optional[Tuple[str, Any]]:
    """Ask `llm` a question. Returns (response_text, new_context), or None on failure.

    Pass new_context as `context` to continue the conversation, along with the
    system prompt, which the context does not hold.
    """
    if llm is None:
        return None
    try:
        result = llm.generate_response(query, context=context, system_prompt=system_prompt)
    except Exception as e:
        logger.warning(_("LLM call failed: {0}").format(e))
        return None
    text = (result.response or "").strip()
    if not text:
        return None
    return text, result.context
