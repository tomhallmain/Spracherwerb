"""Config loading, focused on how a JSON null is treated.

`set_values` coerces each key to a declared type. A null coerced by `str`
becomes the string "None", which reads as a real value everywhere downstream
and silently defeats the `is None` fallbacks in `Config.__init__` -- so a null
has to mean "not set" and leave the default alone.
"""

import json
import os
from pathlib import Path

import pytest

from utils.config import Config

_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
_CONFIG_EXAMPLE = os.path.join(_PROJECT_ROOT, "configs", "config_example.json")
_BLACKLIST_EXAMPLE = os.path.join(
    _PROJECT_ROOT, "library_data", "data", "blacklist_example.json")


#: Sentinel for "delete this key" in config_from(), distinct from a JSON null.
_REMOVE = object()


@pytest.fixture
def config_from(tmp_path):
    """Build a Config from config_example.json with *overrides* applied.

    The example ships a real user path -- ``backup_dir`` expands ``{HOME}`` --
    and a Config built straight from it resolves that against the developer's
    own home directory. Config.__init__ only stats it, but ``backup_dir`` is where TranslationDataManager writes its backup,
    so anything reached from such a config would write there for real. Pinned
    into tmp_path here for the same reason tests/conftest.py pins them for the
    singleton.
    """
    def build(**overrides):
        with open(_CONFIG_EXAMPLE, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        backup_dir = tmp_path / "backup"
        backup_dir.mkdir(exist_ok=True)
        payload["backup_dir"] = str(backup_dir)
        payload["blacklist_file"] = str(_BLACKLIST_EXAMPLE)
        for key, value in overrides.items():
            if value is _REMOVE:
                payload.pop(key, None)
            else:
                payload[key] = value
        path = tmp_path / "config.json"
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle)
        return Config(config_path=str(path))
    return build


class TestNullMeansNotSet:
    def test_a_null_string_does_not_become_the_word_none(self, config_from):
        config = config_from(teikr_client_id=None)
        assert config.teikr_client_id is None

    def test_source_language_null_reaches_the_system_default(self, config_from):
        """The fallback in __init__ is `if self.source_language is None`, which
        never fires once the null has been coerced to a string."""
        config = config_from(source_language=None)
        assert config.source_language is not None
        assert config.source_language != "None"

    def test_a_null_int_keeps_its_default(self, config_from):
        default = config_from().font_size
        config = config_from(font_size=None)
        assert config.font_size == default

    def test_a_null_bool_keeps_its_default(self, config_from):
        default = config_from().enable_dark_mode
        config = config_from(enable_dark_mode=None)
        assert config.enable_dark_mode == default


class TestFixtureIsolation:
    """The fixture must not hand back a config aimed at real user data."""

    def test_backup_dir_is_inside_the_test_directory(self, config_from, tmp_path):
        config = config_from()
        assert config.backup_dir is not None
        assert str(config.backup_dir).startswith(str(tmp_path))

    def test_backup_dir_is_not_the_one_the_example_ships(self, config_from):
        """Naming the real path rather than excluding a directory tree: on
        Windows pytest's tmp_path lives under the home directory too, so
        "outside ~" says nothing about isolation."""
        with open(_CONFIG_EXAMPLE, "r", encoding="utf-8") as handle:
            shipped = json.load(handle)["backup_dir"]
        real = os.path.normpath(
            shipped.replace("{HOME}", os.path.expanduser("~")))
        config = config_from()
        assert os.path.normpath(config.backup_dir).casefold() != real.casefold()


class TestValuesStillLoad:
    def test_a_real_string_is_applied(self, config_from):
        config = config_from(teikr_client_id="my-laptop")
        assert config.teikr_client_id == "my-laptop"

    def test_a_real_int_is_applied(self, config_from):
        config = config_from(server_port=6123)
        assert config.server_port == 6123

    def test_a_numeric_string_is_still_coerced(self, config_from):
        """Coercion is the point of the type argument; only null opts out."""
        config = config_from(server_port="6123")
        assert config.server_port == 6123

    def test_a_missing_key_keeps_its_default(self, config_from):
        config = config_from(teikr_client_id=_REMOVE)
        assert config.teikr_client_id is None


class TestLearningConfig:
    def test_values_from_the_file_are_merged_over_the_defaults(self, config_from):
        default = config_from(learning_config=_REMOVE).learning_config
        config = config_from(learning_config={"max_new_words_per_session": 3})
        assert config.learning_config == {**default, "max_new_words_per_session": 3}


class TestSaveValues:
    @staticmethod
    def _stored(path):
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)

    def test_other_values_in_the_file_are_kept(self, config_from):
        config = config_from(unknown_key="kept")
        before = self._stored(config.config_path)
        assert config.save_values({"font_size": 20})
        assert config.font_size == 20
        assert self._stored(config.config_path) == {**before, "font_size": 20}

    def test_an_unreadable_file_is_left_alone(self, config_from):
        config = config_from()
        before = config.font_size
        with open(config.config_path, "w", encoding="utf-8") as handle:
            handle.write("{broken")
        assert not config.save_values({"font_size": before + 1})
        assert config.font_size == before
        with open(config.config_path, encoding="utf-8") as handle:
            assert handle.read() == "{broken"

    def test_without_a_config_file_one_is_created_in_the_configs_dir(
            self, config_from, tmp_path, monkeypatch):
        """The example comes from the project and must stay as it is; the new
        file belongs in the overridden directory, not beside the example."""
        project_configs = tmp_path / "project_configs"
        override = tmp_path / "empty_configs"
        project_configs.mkdir()
        override.mkdir()
        example = project_configs / "config_example.json"
        os.replace(config_from().config_path, example)
        before = self._stored(example)
        monkeypatch.setattr(Config, "EXAMPLE_CONFIG_LOC", str(example))
        monkeypatch.setenv("SPRACHERWERB_CONFIGS_DIR", str(override))

        config = Config()
        assert config.save_values({"font_size": 20})

        assert self._stored(example) == before
        assert os.listdir(project_configs) == ["config_example.json"]
        assert self._stored(override / "config.json") == {**before, "font_size": 20}


class TestMovedPaths:
    """Paths in config.json that name files since moved out of the repo."""

    @pytest.fixture
    def repo(self, tmp_path, monkeypatch):
        repo = tmp_path / "repo"
        monkeypatch.setattr("utils.app_paths.REPO_ROOT", str(repo))
        return repo

    def test_blacklist_and_voices_are_found_where_they_went(self, config_from, repo):
        configs = Path(os.environ["SPRACHERWERB_CONFIGS_DIR"])
        blacklist = configs / "library_data" / "blacklist.json"
        blacklist.parent.mkdir()
        blacklist.write_text("[]", encoding="utf-8")
        voices = configs / "piper_voices"
        voices.mkdir()

        config = config_from(
            blacklist_file=str(repo / "library_data" / "data" / "blacklist.json"),
            piper_voices_dir=str(repo / "configs" / "piper_voices"),
        )

        assert Path(config.blacklist_file) == blacklist
        assert Path(config.piper_voices_dir) == voices

    def test_a_bare_name_finds_the_shipped_example(self, config_from):
        config = config_from(blacklist_file="blacklist_example.json")
        assert os.path.samefile(config.blacklist_file, _BLACKLIST_EXAMPLE)
