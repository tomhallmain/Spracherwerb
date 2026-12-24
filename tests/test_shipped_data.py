"""The files shipped with the app are found, from any working directory."""

from pathlib import Path

import pytest

from lib import app_paths
from Spracherwerb.config import Config
from Spracherwerb.learning.activity_registry import ActivityRegistry
from Spracherwerb.learning.activity_types import ActivityType
from Spracherwerb.learning.prompter import Prompter


@pytest.fixture(autouse=True)
def elsewhere(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)


def test_the_resource_root_is_the_repo_root():
    assert (Path(app_paths.RESOURCE_ROOT) / "pytest.ini").is_file()


@pytest.mark.parametrize("parts", [
    ("config_example.json",),
    ("blacklist_default.enc",),
    ("prompts", "gutenberg_search.txt"),
    ("prompts", "gutenberg_selection.txt"),
    ("dictionaries", "dictionary_en.txt"),
])
def test_data_files_exist(parts):
    assert Path(app_paths.data_path(*parts)).is_file()


def test_the_example_config_is_found():
    assert Path(Config.EXAMPLE_CONFIG_LOC).is_file()


@pytest.mark.parametrize("activity_type", list(ActivityType))
def test_every_activity_finds_its_prompt(activity_type):
    module = ActivityRegistry.create(activity_type)
    assert Prompter().get_prompt(module.activity_prompt_name())
