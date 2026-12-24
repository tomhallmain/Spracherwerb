"""Spracherwerb's interface to the LLM package.

LLM adds what is specific to this app to extensions.llm: the running
conversation of a lesson, and rejection of text the TTS model cannot speak or
that matches the blacklist.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

from extensions.llm import (
    PRIORITY_INTERACTIVE,
    GenerationRequest,
    LLMClient,
    LLMResponseException,
    Message,
)
from library_data.blacklist import Blacklist, BlacklistMode
from utils.llm_config import get_llm_client
from utils.logging_setup import get_logger
from utils.translations import _
from utils.utils import Utils

logger = get_logger(__name__)

# Text some models append when they imitate an interrupted chat.
_CUT_OFF_NOTE = (
    "---\n\n**Note:** The assistant's response is cut off due to the user "
    "stopping the interaction.\n\n---"
)
_MAX_CJK_PERCENT = 50
# Requests made after the first when responses match the blacklist.
_MAX_REGENERATIONS = 3


@dataclass
class LLMResult:
    """*context* is the conversation up to and including this response,
    without the system prompt; pass it to the next request to continue."""

    response: str
    context: List[Message] = field(default_factory=list)
    truncated: bool = False
    truncation_reason: str = ""


def speakable_text(text: str) -> str:
    """*text* without the cut-off note, or "" if it is mostly CJK
    characters, which the Coqui TTS model does not support."""
    if Utils.get_cjk_character_ratio(text, _MAX_CJK_PERCENT):
        return ""
    if _CUT_OFF_NOTE not in text:
        return text
    if Utils.get_cjk_character_ratio(text[:text.find(_CUT_OFF_NOTE)].strip(), _MAX_CJK_PERCENT):
        return ""
    return text.replace(_CUT_OFF_NOTE, "").strip()


class LLM:
    """The client is looked up for each request, so changed settings apply
    to the next one."""

    def __init__(self, config_obj=None, client: Optional[LLMClient] = None):
        """*client* replaces the shared client."""
        self._config_obj = config_obj
        self._fixed_client = client

    @classmethod
    def from_config(cls, config_obj=None) -> "LLM":
        return cls(config_obj)

    def _client(self) -> LLMClient:
        return self._fixed_client or get_llm_client(self._config_obj)

    def generate_response(
        self,
        query: str,
        context: Optional[List[Message]] = None,
        system_prompt: Optional[str] = None,
        timeout: Optional[float] = None,
    ) -> LLMResult:
        """Ask *query*, continuing the conversation in *context* if given.

        The system prompt is not part of the context: pass it with every
        request it should apply to. Without *timeout* the configured one
        applies, raised by the client for models that reason first. A response
        that matches the blacklist is asked for again, unless what it matches
        is in the prompt or the conversation too. Blocks; raises
        LLMResponseException if the generation failed or gave no usable text.
        """
        client = self._client()
        conversation = [*(context or []), Message.user(query)]
        messages = [Message.system(system_prompt), *conversation] if system_prompt else conversation
        logger.info(f"Asking LLM {client.settings.model or '(server default)'}:\n{query}")
        exempt_text = "\n".join(message.text for message in messages)
        for _attempt in range(1 + _MAX_REGENERATIONS):
            result = client.generate(
                GenerationRequest(messages, timeout=timeout), priority=PRIORITY_INTERACTIVE)
            text = speakable_text(result.text)
            if not text.strip():
                raise LLMResponseException(_("The LLM response contains no usable text"))
            if self._is_acceptable(text, exempt_text):
                return LLMResult(
                    text,
                    [*conversation, Message.assistant(text)],
                    result.truncated,
                    result.truncation_reason,
                )
        raise LLMResponseException(_("Every LLM response matched the blacklist"))

    @staticmethod
    def _is_acceptable(text: str, exempt_text: str) -> bool:
        matches = Blacklist.find_matches(text, exempt_text)
        if not matches:
            return True
        items = ", ".join(sorted(set(matches.values())))
        if Blacklist.mode() is BlacklistMode.LOG_ONLY:
            logger.info(_("An LLM response matches the blacklist: {0}").format(items))
            return True
        logger.info(_("Rejected an LLM response that matches the blacklist: {0}").format(items))
        return False
