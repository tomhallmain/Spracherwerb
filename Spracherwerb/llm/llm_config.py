"""Builds LLM settings and the shared client from the app's configuration.

extensions.llm takes its settings as an argument; this module is the one
place that reads the llm_* config keys for it.
"""

from __future__ import annotations

import threading
from typing import Optional, Tuple

from extensions.llm import LLMClient, LLMSettings, LLMUnavailable, reset_shared_state
from extensions.llm.settings import BACKEND_OLLAMA
from lib.cache_paths import resolve_cache_subdir
from Spracherwerb.llm.llm_secrets import get_llm_api_key
from lib.logging_setup import get_logger
from lib.translations import _

logger = get_logger(__name__)

# Failure counts and the history file are kept under this key.
STATE_KEY = "lesson"

# Names the application to LLM servers, including hosted ones.
USER_AGENT = "Spracherwerb"

_client_lock = threading.Lock()
_client: Optional[Tuple[LLMSettings, LLMClient]] = None


def _history_dir() -> Optional[str]:
    """Directory for the prompt/response history and the request counts."""
    path = resolve_cache_subdir("llm")
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        logger.debug("Could not create %s: %s", path, e)
        return None
    return str(path)


def llm_settings_from_config(config_obj=None) -> LLMSettings:
    """Raises LLMUnavailable for invalid values."""
    if config_obj is None:
        from Spracherwerb.config import config as config_obj
    c = config_obj
    try:
        return LLMSettings(
            user_agent=USER_AGENT,
            backend=getattr(c, "llm_backend", "") or BACKEND_OLLAMA,
            base_url=getattr(c, "llm_base_url", "") or None,
            api_key=get_llm_api_key(c),
            model=getattr(c, "llm_model_name", ""),
            timeout_seconds=getattr(c, "llm_timeout_seconds", 180.0),
            max_concurrent_requests=getattr(c, "llm_max_concurrent_requests", 1),
            context_length=getattr(c, "llm_context_length", None),
            keep_alive=getattr(c, "llm_keep_alive", ""),
            daily_request_limit=getattr(c, "llm_daily_request_limit", 0),
            use_streaming=getattr(c, "llm_use_streaming", False),
            stream_redundancy=getattr(c, "llm_stream_redundancy", False),
            thinking_budget_chars=getattr(c, "llm_thinking_budget_chars", None),
            track_prompts_and_responses=getattr(c, "llm_track_prompts_and_responses", False),
            history_dir=_history_dir(),
            state_key=STATE_KEY,
        )
    except (TypeError, ValueError) as e:
        raise LLMUnavailable(_("The LLM configuration is invalid: {0}").format(e)) from e


def get_llm_client(config_obj=None) -> LLMClient:
    """The shared client, rebuilt when its settings change.

    Raises LLMUnavailable when the configuration is invalid."""
    global _client
    settings = llm_settings_from_config(config_obj)
    with _client_lock:
        if _client is not None:
            if _client[0] == settings:
                return _client[1]
            # Failure counts and health belong to the old server or model.
            reset_shared_state()
        client = LLMClient(settings)
        _client = (settings, client)
        return client


def clear_llm_client() -> None:
    global _client
    with _client_lock:
        _client = None
    reset_shared_state()
