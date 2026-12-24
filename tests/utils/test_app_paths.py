"""utils/app_paths.py: the per-user directories, their overrides, and moving
user files out of the repo. Every test works on a fake repo in tmp_path."""

import logging
import os

import pytest

from utils import app_paths

_FAKE_OVERRIDE = "SPRACHERWERB_TEST_FAKE_OVERRIDE"


@pytest.fixture(autouse=True)
def fake_repo(tmp_path, monkeypatch):
    """An empty REPO_ROOT; returns a writer for files in it."""
    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.setattr(app_paths, "REPO_ROOT", str(repo))
    monkeypatch.setattr(app_paths, "_logger", lambda: logging.getLogger("test_app_paths"))

    def write(relative_path, content="legacy"):
        path = repo / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    write.root = repo
    return write


@pytest.fixture
def target(tmp_path):
    return tmp_path / "moved"


class TestAppDataDir:
    def test_override_wins(self, monkeypatch, tmp_path):
        monkeypatch.setenv(app_paths.APP_DATA_DIR_ENV, str(tmp_path / "x"))
        assert app_paths.app_data_dir() == str(tmp_path / "x")

    def test_windows(self, monkeypatch):
        monkeypatch.delenv(app_paths.APP_DATA_DIR_ENV)
        monkeypatch.setattr(app_paths.sys, "platform", "win32")
        monkeypatch.setenv("APPDATA", os.path.join("X:", "Roaming"))
        assert app_paths.app_data_dir() == os.path.join("X:", "Roaming", "spracherwerb")

    @pytest.mark.parametrize("platform", ["linux", "darwin"])
    def test_other_platforms(self, monkeypatch, platform):
        monkeypatch.delenv(app_paths.APP_DATA_DIR_ENV)
        monkeypatch.setattr(app_paths.sys, "platform", platform)
        expected = os.path.join(os.path.expanduser("~"), ".local", "share", "spracherwerb")
        assert app_paths.app_data_dir() == expected


def test_parts_sit_in_the_app_data_dir_without_their_own_override(monkeypatch, tmp_path):
    root = tmp_path / "root"
    monkeypatch.setenv(app_paths.APP_DATA_DIR_ENV, str(root))
    for name in (app_paths.CONFIGS_DIR_ENV, app_paths.CACHE_DIR_ENV, app_paths.LOG_DIR_ENV):
        monkeypatch.delenv(name, raising=False)
    assert app_paths.configs_dir() == str(root / "configs")
    assert app_paths.cache_dir() == str(root / "cache")
    assert app_paths.logs_dir() == str(root / "logs")


class TestMovingConfigs:
    def test_user_files_move_and_shipped_ones_stay(self, fake_repo, target):
        stays = [
            fake_repo("configs/config_example.json"),
            fake_repo("library_data/data/blacklist_example.json"),
            fake_repo("library_data/data/backup/translations_structured_backup.json"),
        ]
        fake_repo("configs/config.json", "mine")
        fake_repo("configs/piper_voices/de.onnx")
        fake_repo("library_data/data/blacklist.json", "my list")

        app_paths._migrate_configs(str(target))

        assert (target / "config.json").read_text(encoding="utf-8") == "mine"
        assert (target / "piper_voices" / "de.onnx").is_file()
        assert (target / "library_data" / "blacklist.json").read_text(encoding="utf-8") == "my list"
        assert all(path.is_file() for path in stays)
        assert sorted(os.listdir(target)) == ["config.json", "library_data", "piper_voices"]
        assert os.listdir(target / "library_data") == ["blacklist.json"]

    def test_an_existing_file_is_never_overwritten(self, fake_repo, target):
        source = fake_repo("configs/config.json", "legacy")
        target.mkdir()
        (target / "config.json").write_text("current", encoding="utf-8")
        app_paths._migrate_configs(str(target))
        assert (target / "config.json").read_text(encoding="utf-8") == "current"
        assert source.read_text(encoding="utf-8") == "legacy"

    def test_nothing_to_move(self, target):
        app_paths._migrate_configs(str(target))
        assert not target.exists()


class TestMovingCache:
    def test_files_go_to_their_places(self, fake_repo, target):
        for path in ("app_info_cache.enc", "app_info_cache.enc.bak2", "learning_memory",
                     "cache/gutenberg/books.json", "tts_output/a.mp3"):
            fake_repo(path)
        app_paths._migrate_cache(str(target))
        for path in ("app_info_cache.enc", "app_info_cache.enc.bak2", "learning_memory",
                     "gutenberg/books.json", "tts_output/a.mp3"):
            assert (target / path).is_file(), path

    def test_folders_are_merged_file_by_file(self, fake_repo, target):
        kept = fake_repo("cache/gutenberg/books.json", "legacy")
        fake_repo("cache/gutenberg/other.json", "legacy")
        fake_repo("cache/wordnet/words.json", "legacy")
        for name in ("gutenberg", "wordnet"):
            (target / name).mkdir(parents=True)
        (target / "gutenberg" / "books.json").write_text("current", encoding="utf-8")

        app_paths._migrate_cache(str(target))

        assert (target / "gutenberg" / "books.json").read_text(encoding="utf-8") == "current"
        assert kept.is_file()
        assert (target / "gutenberg" / "other.json").is_file()
        assert (target / "wordnet" / "words.json").is_file()
        assert not (fake_repo.root / "cache" / "wordnet").exists()


class TestMigrateOnce:
    """The real overrides stay set; a stand-in name is checked in their place."""

    @pytest.fixture(autouse=True)
    def fresh_state(self, monkeypatch):
        monkeypatch.setattr(app_paths, "_migrated", set())
        monkeypatch.setattr(app_paths, "_OVERRIDE_ENVS", (_FAKE_OVERRIDE,))
        monkeypatch.delenv(_FAKE_OVERRIDE, raising=False)

    def test_runs_once(self):
        calls = []
        app_paths._migrate_once("k", calls.append, "target")
        app_paths._migrate_once("k", calls.append, "target")
        assert calls == ["target"]

    def test_skipped_under_an_override(self, monkeypatch):
        monkeypatch.setenv(_FAKE_OVERRIDE, "x")
        calls = []
        app_paths._migrate_once("k", calls.append, "target")
        assert calls == []

    def test_a_failure_does_not_reach_the_caller(self):
        def fail(_target):
            raise RuntimeError("disk full")

        app_paths._migrate_once("k", fail, "target")

    def test_configs_dir_moves_the_config(self, fake_repo):
        fake_repo("configs/moved_by_test.json")
        assert os.path.isfile(os.path.join(app_paths.configs_dir(), "moved_by_test.json"))


def test_overrides_that_prevent_moving():
    assert set(app_paths._OVERRIDE_ENVS) == {
        "SPRACHERWERB_APP_DATA_DIR", "SPRACHERWERB_CONFIGS_DIR", "SPRACHERWERB_CACHE_DIR"}


class TestFollowMove:
    def test_unrelated_and_existing_paths_are_unchanged(self, fake_repo, tmp_path):
        existing = fake_repo("configs/voice.onnx")
        for path in (str(existing), str(tmp_path / "nowhere" / "x.json")):
            assert app_paths.follow_move(path) == path

    def test_moved_file_is_found(self, fake_repo):
        moved = os.path.join(app_paths.configs_dir(), "voice.onnx")
        with open(moved, "w", encoding="utf-8") as handle:
            handle.write("voice")
        old = os.path.join(str(fake_repo.root), "configs", "voice.onnx")
        assert app_paths.follow_move(old) == moved
