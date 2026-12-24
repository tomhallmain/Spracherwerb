"""src/Spracherwerb/blacklist.py: matching, storage, import and export. The words
are made up, so no test depends on what the shipped default contains."""

import json
import re

import pytest

from Spracherwerb.blacklist import Blacklist, BlacklistItem, BlacklistMode
from Spracherwerb.persistence.app_info_cache import app_info_cache

DETAILED = [
    BlacklistItem("zz plain"),
    BlacklistItem("zz disabled", enabled=False),
    BlacklistItem("zz(a|b)", use_regex=True, use_word_boundary=False,
                  use_space_as_optional_nonword=False, exception_pattern="zz allowed", english_only=True),
]


def strings():
    return [item.string for item in Blacklist.items()]


class TestMatching:
    @pytest.mark.parametrize("text, expected", [
        ("ein Quax hier", True),
        ("QUAXEN", True),
        ("Quäx", True),
        ("Aquax", False),
        ("qua x", False),
    ])
    def test_a_word_matches_from_its_start(self, text, expected):
        assert BlacklistItem("quax").matches(text) is expected

    def test_without_word_boundary_it_matches_inside_a_word(self):
        assert BlacklistItem("quax", use_word_boundary=False).matches("Aquax")

    @pytest.mark.parametrize("text", ["quax zorp", "quax-zorp", "quaxzorp", "quax... zorp"])
    def test_a_space_matches_punctuation_or_nothing(self, text):
        assert BlacklistItem("quax zorp").matches(text)
        assert BlacklistItem("quax zorp", use_regex=True).matches(text)

    def test_a_space_can_be_literal(self):
        item = BlacklistItem("quax zorp", use_space_as_optional_nonword=False)
        assert item.matches("quax zorp")
        assert not item.matches("quax-zorp")

    def test_plain_text_is_not_read_as_a_regex(self):
        assert BlacklistItem("quax (z)").matches("quax (z)")
        assert not BlacklistItem("qu.x").matches("quax")

    @pytest.mark.parametrize("pattern, text, expected", [
        ("qua(x|z)", "quaz", True),
        ("qua[xz]", "quaz", True),
        ("q*x", "quabbelx", True),
        ("quax(\\W|$)", "quax", True),
        ("quax(\\W|$)", "quaxen", False),
        ("quax(?!en)", "quaxen", False),
    ])
    def test_regex(self, pattern, text, expected):
        assert BlacklistItem(pattern, use_regex=True).matches(text) is expected

    def test_text_matching_the_exception_is_let_through(self):
        item = BlacklistItem("quax", exception_pattern="quaxsalber")
        assert item.matches("quax")
        assert not item.matches("Quaxsalber")

    def test_an_invalid_regex_raises(self):
        with pytest.raises(re.error):
            BlacklistItem("(", use_regex=True)


class TestFindMatches:
    def test_each_matching_part_names_its_item(self):
        Blacklist.set_items([BlacklistItem("quax"), BlacklistItem("zorp")])
        assert Blacklist.find_matches("Ein Quax, ein Hund, (zorpig)") == {"Ein Quax": "quax", "zorpig": "zorp",
                                                                       "Ein Quax, ein Hund, (zorpig": "quax"}

    def test_disabled_items_do_not_match(self):
        Blacklist.set_items([BlacklistItem("quax", enabled=False)])
        assert Blacklist.find_matches("quax") == {}

    def test_items_in_the_exempt_text_are_ignored(self):
        Blacklist.set_items([BlacklistItem("quax"), BlacklistItem("zorp")])
        assert Blacklist.find_matches("Der Quax", "Was heißt Quax?") == {}
        assert Blacklist.find_matches("Quax und Zorp", "Was heißt Quax?") == {"Quax und Zorp": "zorp"}


class TestEnglishOnly:
    @pytest.fixture(autouse=True)
    def items(self):
        Blacklist.set_items([BlacklistItem("dick", english_only=True)])

    @pytest.mark.parametrize("text", [
        "Der Baum ist dick.",
        "dick",
        "dick - thick",
        "der dicke Mann = the fat man",
        'The word "dick" means thick.',
        "You can use **dick** for people and things.",
        "The adjectives are:\ndick, dünn",
    ])
    def test_other_languages_and_quoted_words_are_not_checked(self, text):
        assert Blacklist.find_matches(text) == {}

    @pytest.mark.parametrize("text", [
        "He is a dick to them.",
        "Das heißt: he is a dick to them",
    ])
    def test_english_passages_are_checked(self, text):
        assert set(Blacklist.find_matches(text).values()) == {"dick"}

    def test_an_item_for_any_language_still_matches_german(self):
        Blacklist.set_items([BlacklistItem("dick")])
        assert set(Blacklist.find_matches("Der Baum ist dick.").values()) == {"dick"}


class TestList:
    def test_items_are_sorted_and_replace_those_with_the_same_text(self):
        Blacklist.add(BlacklistItem("zorp"), BlacklistItem("quax"))
        Blacklist.add(BlacklistItem("zorp", enabled=False))
        assert [(item.string, item.enabled) for item in Blacklist.items()] == [("quax", True), ("zorp", False)]

    def test_a_change_leaves_the_list_being_read_alone(self):
        Blacklist.add(BlacklistItem("quax"))
        reading = Blacklist.items()
        Blacklist.add(BlacklistItem("zorp"))
        Blacklist.remove("quax")
        assert [item.string for item in reading] == ["quax"]
        assert strings() == ["zorp"]


class TestStorage:
    def test_the_shipped_default_loads(self):
        Blacklist.load()
        assert Blacklist.uses_default()
        assert Blacklist.items()

    def test_the_users_list_loads_again(self):
        Blacklist.set_items(DETAILED)
        Blacklist.save()
        expected = Blacklist.items()
        Blacklist.set_items([])
        Blacklist.load()
        assert Blacklist.items() == expected
        assert not Blacklist.uses_default()

    def test_an_emptied_list_stays_empty(self):
        Blacklist.save()
        Blacklist.load()
        assert Blacklist.items() == [] and not Blacklist.uses_default()

    def test_restoring_the_default_discards_the_users_list(self):
        Blacklist.write_default([BlacklistItem("quax")])
        Blacklist.set_items([BlacklistItem("zorp")])
        Blacklist.save()
        Blacklist.restore_default()
        assert strings() == ["quax"] and Blacklist.uses_default()

    def test_an_unreadable_default_loads_as_an_empty_list(self, monkeypatch, tmp_path):
        monkeypatch.setattr("Spracherwerb.blacklist.DEFAULT_BLACKLIST_FILE", str(tmp_path / "missing.enc"))
        Blacklist.load()
        assert Blacklist.items() == [] and Blacklist.uses_default()

    def test_a_written_default_reads_back(self):
        Blacklist.write_default(DETAILED)
        assert Blacklist.read_default() == DETAILED

    def test_the_mode_loads_again(self, monkeypatch):
        Blacklist.set_mode(BlacklistMode.REGENERATE)
        monkeypatch.setattr(Blacklist, "_mode", BlacklistMode.LOG_ONLY)
        Blacklist.load()
        assert Blacklist.mode() is BlacklistMode.REGENERATE

    def test_matches_are_only_logged_by_default(self):
        Blacklist.load()
        assert Blacklist.mode() is BlacklistMode.LOG_ONLY

    def test_the_shipped_default_checks_only_english(self):
        assert all(item.english_only for item in Blacklist.read_default())

    def test_invalid_stored_entries_are_skipped(self):
        app_info_cache.set("tag_blacklist", [
            {"string": "quax", "type": "general"}, {"string": "(", "use_regex": True}, {"string": " "}, None])
        Blacklist.load()
        assert strings() == ["quax"]


class TestFiles:
    @pytest.mark.parametrize("extension", ["csv", "json"])
    def test_every_option_survives_export_and_import(self, tmp_path, extension):
        Blacklist.set_items(DETAILED)
        expected = Blacklist.items()
        path = str(tmp_path / f"list.{extension}")
        Blacklist.export_file(path)
        Blacklist.set_items([])
        assert Blacklist.import_file(path) == len(expected)
        assert Blacklist.items() == expected

    @pytest.mark.parametrize("extension", ["csv", "json", "txt"])
    def test_importing_an_export_adds_nothing(self, tmp_path, extension):
        Blacklist.set_items([BlacklistItem("quax"), BlacklistItem("zorp")])
        path = str(tmp_path / f"list.{extension}")
        Blacklist.export_file(path)
        Blacklist.import_file(path)
        assert strings() == ["quax", "zorp"]

    @pytest.mark.parametrize("name, content, expected", [
        ("a.json", json.dumps(["quax", {"string": "zorp", "enabled": False}]), [("quax", True), ("zorp", False)]),
        ("a.csv", "string,enabled\nquax,true\nzorp,false\n", [("quax", True), ("zorp", False)]),
        ("a.csv", "quax\nzorp\n", [("quax", True), ("zorp", True)]),
        ("a.txt", "quax\n# comment\n\nzorp\n", [("quax", True), ("zorp", True)]),
    ])
    def test_simple_formats(self, tmp_path, name, content, expected):
        path = tmp_path / name
        path.write_text(content, encoding="utf-8")
        assert Blacklist.import_file(str(path)) == 2
        assert [(item.string, item.enabled) for item in Blacklist.items()] == expected

    def test_a_json_file_that_is_not_a_list_raises(self, tmp_path):
        path = tmp_path / "a.json"
        path.write_text("{}", encoding="utf-8")
        with pytest.raises(ValueError):
            Blacklist.import_file(str(path))
