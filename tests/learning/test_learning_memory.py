"""Learning progress is kept between runs."""

import json
from pathlib import Path

import pytest

from Spracherwerb.learning import learning_memory
from Spracherwerb.learning.learning_memory import LearningMemory

_PROGRESS = ("vocabulary_learned", "grammar_points_covered", "activity_progress")


def _forget():
    """The state of a process that has just started."""
    for name in _PROGRESS:
        setattr(LearningMemory, name, {})
    LearningMemory._can_save = True


@pytest.fixture(autouse=True)
def fresh_memory():
    before = {name: getattr(LearningMemory, name) for name in (*_PROGRESS, "_can_save")}
    _forget()
    yield
    for name, value in before.items():
        setattr(LearningMemory, name, value)


@pytest.fixture
def memory_file():
    return Path(learning_memory._memory_file())


def test_progress_survives_a_restart():
    LearningMemory.update_vocabulary("de", "Größe")
    LearningMemory.update_vocabulary("de", "Hund")
    LearningMemory.update_grammar("de", "word order")

    _forget()
    LearningMemory.load()

    assert LearningMemory.vocabulary_learned == {"de": ["Größe", "Hund"]}
    assert LearningMemory.grammar_points_covered == {"de": ["word order"]}


def test_new_progress_is_added_to_what_was_saved():
    LearningMemory.update_vocabulary("de", "Hund")
    _forget()
    LearningMemory.load()
    LearningMemory.update_vocabulary("de", "Katze")
    LearningMemory.update_vocabulary("fr", "chien")

    _forget()
    LearningMemory.load()

    assert LearningMemory.vocabulary_learned == {"de": ["Hund", "Katze"], "fr": ["chien"]}


def test_without_a_file_memory_starts_empty(memory_file):
    LearningMemory.load()

    assert LearningMemory.vocabulary_learned == {}
    assert not memory_file.exists()


def test_a_known_word_does_not_rewrite_the_file(memory_file):
    LearningMemory.update_vocabulary("de", "Hund")
    memory_file.unlink()

    LearningMemory.update_vocabulary("de", "Hund")

    assert not memory_file.exists()


@pytest.mark.parametrize("contents", [
    b"{ cut off",
    b"\xff\xfe not text",
    b"[]",
    b'{"vocabulary_learned": ["Hund"]}',
    b'{"vocabulary_learned": {"de": "Hund"}}',
])
def test_a_damaged_file_is_kept_aside(memory_file, contents):
    memory_file.write_bytes(contents)

    LearningMemory.load()
    LearningMemory.update_vocabulary("de", "Katze")

    assert Path(f"{memory_file}.unreadable").read_bytes() == contents
    assert json.loads(memory_file.read_text(encoding="utf-8"))["vocabulary_learned"] == {"de": ["Katze"]}


def test_a_file_that_cannot_be_opened_is_not_overwritten(memory_file, monkeypatch):
    LearningMemory.update_vocabulary("de", "Hund")
    saved = memory_file.read_bytes()
    _forget()

    def locked(*args, **kwargs):
        raise PermissionError("locked")

    with monkeypatch.context() as patch:
        patch.setattr(learning_memory, "open", locked, raising=False)
        LearningMemory.load()
    LearningMemory.update_vocabulary("de", "Katze")

    assert memory_file.read_bytes() == saved


def test_a_failed_save_leaves_the_previous_file(memory_file, monkeypatch):
    LearningMemory.update_vocabulary("de", "Hund")
    saved = memory_file.read_bytes()

    def fail(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(learning_memory.json, "dump", fail)
    LearningMemory.update_vocabulary("de", "Katze")

    assert memory_file.read_bytes() == saved
    assert LearningMemory.vocabulary_learned["de"] == ["Hund", "Katze"]
