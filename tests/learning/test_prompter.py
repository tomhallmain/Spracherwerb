"""Which prompt file is used, and the fallback to translating a topic."""

from pathlib import Path

import pytest

from Spracherwerb.globals import Topic
from Spracherwerb.learning.prompter import Prompter
from lib.app_paths import data_path

_TRANSLATED_TO = sorted(
    path.stem.removeprefix("translate_") for path in Path(data_path("prompts")).glob("translate_*.txt"))


@pytest.fixture
def prompts(tmp_path):
    """A Prompter on a folder of its own, and a function to add files to it."""
    folder = tmp_path / "prompts"

    def add(name, text):
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    prompter = Prompter()
    prompter.prompts_dir = str(folder)
    return prompter, add


def test_a_topic_without_a_prompt_in_the_language_is_translated(prompts, monkeypatch):
    # The real name lookup needs an optional package.
    monkeypatch.setattr("Spracherwerb.learning.prompter.get_english_language_name", lambda code: f"<{code}>")
    prompter, add = prompts
    add("en/quote.txt", "Share a quote.")
    add("translate_de.txt", "Translate into #LANGUAGE: #PROMPT")

    result = prompter.get_prompt_with_language(Topic.QUOTE, "de")

    assert result == "Translate into <de>: Share a quote."


def test_a_topic_with_a_prompt_in_the_language_uses_it(prompts):
    prompter, add = prompts
    add("en/quote.txt", "Share a quote.")
    add("de/quote.txt", "Teile ein Zitat.")
    add("translate_de.txt", "Translate into #LANGUAGE: #PROMPT")

    assert prompter.get_prompt_with_language(Topic.QUOTE, "de") == "Teile ein Zitat."


def test_a_language_folder_comes_before_the_general_prompts(prompts):
    prompter, add = prompts
    add("news.txt", "general")
    assert prompter.get_prompt("news", "de") == "general"
    add("en/news.txt", "English")
    assert prompter.get_prompt("news", "de") == "English"


def test_there_are_shipped_translation_prompts():
    assert "de" in _TRANSLATED_TO


@pytest.mark.parametrize("language_code", _TRANSLATED_TO)
def test_shipped_translation_prompts_are_found_and_filled_in(language_code):
    result = Prompter().get_translation_prompt(language_code, "Testish", "Share a quote.")

    assert "Testish" in result
    assert "Share a quote." in result
    assert "#LANGUAGE" not in result
    assert "#PROMPT" not in result
