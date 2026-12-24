"""Tests for extensions/llm_adapter.py, against a scripted fake backend."""

from types import SimpleNamespace

import pytest

from Spracherwerb.llm_turn import ask_llm
from extensions.llm import LLMClient, LLMResponseException, LLMSettings
from extensions.llm.client import FAILURE_THRESHOLD, THINKING_MODEL_MIN_TIMEOUT
from extensions.llm.types import Delta, Final
from extensions.llm_adapter import _CUT_OFF_NOTE, LLM, speakable_text
from llm_fakes import FakeBackend, text_script


def _llm(*scripts, **settings):
    settings.setdefault("model", "m")
    backend = FakeBackend(*scripts)
    return LLM(client=LLMClient(LLMSettings(**settings), backend)), backend


def _sent(backend, index=-1):
    return [(m.role, m.text) for m in backend.calls[index]["req"].messages]


# -- Text -------------------------------------------------------------------

def test_returns_the_answer_without_reasoning():
    llm, _backend = _llm(text_script("<think>plan</think>", "Guten ", "Tag."))
    result = llm.generate_response("q")
    assert result.response == "Guten Tag."
    assert (result.truncated, result.truncation_reason) == (False, "")


@pytest.mark.parametrize("answer", ["", "  ", "<think>only reasoning</think>", "你好世界，今天的音乐很好听"])
def test_answer_without_speakable_text_raises(answer):
    llm, _backend = _llm(text_script(answer))
    with pytest.raises(LLMResponseException):
        llm.generate_response("q")


def test_cut_off_note_is_removed():
    assert speakable_text("Bis bald.\n\n" + _CUT_OFF_NOTE) == "Bis bald."
    assert speakable_text(_CUT_OFF_NOTE) == ""


# -- Conversation -----------------------------------------------------------

def test_context_continues_the_conversation():
    llm, backend = _llm(text_script("Hallo!"), text_script("Schön!"), text_script("Tschüss!"))
    first = llm.generate_response("Start", system_prompt="Tutor")
    second = llm.generate_response("Gut, danke", context=first.context, system_prompt="Tutor")
    llm.generate_response("Bis bald", context=second.context, system_prompt="Tutor")

    assert _sent(backend, 0) == [("system", "Tutor"), ("user", "Start")]
    assert _sent(backend) == [
        ("system", "Tutor"),
        ("user", "Start"), ("assistant", "Hallo!"),
        ("user", "Gut, danke"), ("assistant", "Schön!"),
        ("user", "Bis bald"),
    ]


def test_a_request_leaves_the_given_context_unchanged():
    llm, _backend = _llm(text_script("a"), text_script("b"))
    context = llm.generate_response("1").context
    llm.generate_response("2", context=context)
    assert [m.text for m in context] == ["1", "a"]


def test_context_holds_no_reasoning():
    llm, _backend = _llm(text_script("<think>plan</think>Hallo!"))
    assert llm.generate_response("q").context[-1].text == "Hallo!"


def test_without_a_system_prompt_none_is_sent():
    llm, backend = _llm(text_script("ok"))
    llm.generate_response("q")
    assert _sent(backend) == [("user", "q")]


def test_ask_llm_carries_the_conversation():
    llm, backend = _llm(text_script("Hallo!"), text_script("Schön!"))
    text, context = ask_llm(llm, "Start", system_prompt="Tutor")
    assert text == "Hallo!"
    assert ask_llm(llm, "Danke", system_prompt="Tutor", context=context)[0] == "Schön!"
    assert ("assistant", "Hallo!") in _sent(backend)


# -- Timeouts ---------------------------------------------------------------

@pytest.mark.parametrize("model, configured, expected", [
    ("gemma3", 25, 25),
    ("qwen3:14b", 25, THINKING_MODEL_MIN_TIMEOUT),
    ("qwen3:14b", 900, 900),
])
def test_configured_timeout_applies(model, configured, expected):
    llm, backend = _llm(text_script("ok"), model=model, timeout_seconds=configured)
    llm.generate_response("q")
    assert backend.calls[0]["timeout"] == expected


def test_explicit_timeout_applies_as_given():
    llm, backend = _llm(text_script("ok"), model="qwen3:14b")
    llm.generate_response("q", timeout=7)
    assert backend.calls[0]["timeout"] == 7


# -- Streaming and redundancy -----------------------------------------------

@pytest.mark.parametrize("settings, streamed", [
    ({}, False), ({"use_streaming": True}, True), ({"stream_redundancy": True}, True),
])
def test_streaming_follows_the_settings(settings, streamed):
    llm, backend = _llm(text_script("ok"), **settings)
    llm.generate_response("q")
    assert backend.calls[0]["stream"] is streamed


def test_exceeded_thinking_budget_raises():
    script = [Delta(reasoning="x" * 100), Delta(text="never"), Final("stop")]
    llm, _backend = _llm(script, stream_redundancy=True, thinking_budget_chars=50)
    with pytest.raises(LLMResponseException):
        llm.generate_response("q")


def test_repeated_paragraph_is_cut_and_marked():
    paragraph = "The quick brown fox jumps over the lazy dog while the band plays on. " * 4
    llm, _backend = _llm(text_script(paragraph, "\n\n" + paragraph, "\n\nnever"), stream_redundancy=True)
    result = llm.generate_response("q")
    assert result.truncated and result.truncation_reason == "repeated_paragraph"
    assert result.response == paragraph.strip()


# -- Failures ---------------------------------------------------------------

def test_requests_are_refused_after_repeated_failures():
    llm, backend = _llm(*[[LLMResponseException("boom")]] * FAILURE_THRESHOLD)
    for _attempt in range(FAILURE_THRESHOLD + 1):
        with pytest.raises(LLMResponseException):
            llm.generate_response("q")
    assert len(backend.calls) == FAILURE_THRESHOLD


def test_ask_llm_returns_none_on_failure():
    llm, _backend = _llm([LLMResponseException("boom")])
    assert ask_llm(llm, "q") is None


def test_invalid_configuration_raises():
    llm = LLM(SimpleNamespace(llm_model_name="m", llm_thinking_budget_chars="many"))
    with pytest.raises(LLMResponseException):
        llm.generate_response("q")
