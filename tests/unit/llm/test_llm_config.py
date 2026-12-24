"""Tests for src/Spracherwerb/llm/llm_config.py, with a stand-in config object."""

from types import SimpleNamespace

import pytest

from extensions.llm import LLMUnavailable
from Spracherwerb.llm.llm_config import USER_AGENT, get_llm_client, llm_settings_from_config


def _config(**overrides):
    values = dict(llm_model_name="shared", llm_stream_redundancy=False, llm_thinking_budget_chars=None)
    values.update(overrides)
    return SimpleNamespace(**values)


def test_defaults_to_local_ollama():
    s = llm_settings_from_config(_config())
    assert (s.backend, s.model, s.timeout_seconds) == ("ollama", "shared", 180.0)
    assert s.resolved_base_url.endswith(":11434")
    assert not s.is_remote
    assert s.user_agent == USER_AGENT


def test_example_config_is_valid():
    """The test configuration is a copy of config_example.json."""
    s = llm_settings_from_config()
    assert (s.backend, s.model, s.timeout_seconds) == ("ollama", "", 180.0)
    assert s.use_streaming and s.stream_redundancy
    assert s.thinking_budget_chars == 8000


def test_connection_values_are_passed_through():
    s = llm_settings_from_config(_config(
        llm_backend="openai_compatible", llm_base_url="https://api.example.com/v1/", llm_api_key="sk-test",
        llm_max_concurrent_requests=2, llm_daily_request_limit=50, llm_context_length=8192,
        llm_keep_alive="10m", llm_timeout_seconds=90,
    ))
    assert (s.backend, s.resolved_base_url, s.api_key) == (
        "openai_compatible", "https://api.example.com/v1", "sk-test")
    assert (s.max_concurrent_requests, s.daily_request_limit) == (2, 50)
    assert (s.context_length, s.keep_alive, s.timeout_seconds) == (8192, "10m", 90.0)
    assert s.is_remote


@pytest.mark.parametrize("override", [
    {"llm_thinking_budget_chars": "many"},
    {"llm_backend": "nope"},
    {"llm_timeout_seconds": "soon"},
    {"llm_daily_request_limit": -1},
])
def test_invalid_configuration_is_unavailable(override):
    with pytest.raises(LLMUnavailable):
        llm_settings_from_config(_config(**override))


def test_client_is_reused_until_settings_change():
    c = _config()
    first = get_llm_client(c)
    assert get_llm_client(c) is first
    c.llm_model_name = "other"
    assert get_llm_client(c) is not first
