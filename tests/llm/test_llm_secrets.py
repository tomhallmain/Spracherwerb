"""Tests for src/Spracherwerb/llm/llm_secrets.py, with a dict in place of the encrypted
store. The config file is the per-test copy."""

import json
from types import SimpleNamespace

import pytest

from Spracherwerb.llm import llm_secrets
from Spracherwerb.config import config
from Spracherwerb.llm.llm_secrets import get_llm_api_key, set_llm_api_key


@pytest.fixture(autouse=True)
def store(monkeypatch):
    values = {}

    def save(_service, _app, key_id, value):
        values[key_id] = value
        return True

    monkeypatch.setattr("lib.encryptor.store_encrypted_password", save)
    monkeypatch.setattr("lib.encryptor.retrieve_encrypted_password", lambda _s, _a, key_id: values.get(key_id))
    monkeypatch.setattr("lib.encryptor.delete_stored_password", lambda _s, _a, key_id: values.pop(key_id, None))
    return values


def _stored_config():
    with open(config.config_path, encoding="utf-8") as f:
        return json.load(f)


def _enter_key(value):
    """As if the user had written it into config.json before the start."""
    assert config.save_values({"llm_api_key": value})


def test_other_config_objects_supply_their_own_key():
    assert get_llm_api_key(SimpleNamespace(llm_api_key="sk-test")) == "sk-test"
    assert get_llm_api_key(SimpleNamespace()) == ""


def test_no_key_is_an_empty_string():
    assert get_llm_api_key() == ""


def test_stored_key_is_read_back(store):
    assert set_llm_api_key(" sk-1 ")
    assert store == {"llm_api_key": "sk-1"}
    llm_secrets.forget_cached_api_key()
    assert get_llm_api_key() == "sk-1"


def test_empty_value_deletes_the_key(store):
    set_llm_api_key("sk-1")
    assert set_llm_api_key("")
    assert store == {}
    assert get_llm_api_key() == ""


def test_key_in_config_moves_into_the_store(store):
    _enter_key("sk-plain")
    before = _stored_config()
    assert get_llm_api_key() == "sk-plain"
    assert store == {"llm_api_key": "sk-plain"}
    assert config.llm_api_key == ""
    assert _stored_config() == {**before, "llm_api_key": ""}
    assert get_llm_api_key() == "sk-plain"


def test_key_stays_in_config_when_the_store_fails(monkeypatch):
    monkeypatch.setattr("lib.encryptor.store_encrypted_password", lambda *_a: False)
    _enter_key("sk-plain")
    assert get_llm_api_key() == "sk-plain"
    assert _stored_config()["llm_api_key"] == "sk-plain"
    assert set_llm_api_key("sk-2") is False
