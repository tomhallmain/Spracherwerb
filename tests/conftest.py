"""
Root conftest for the Spracherwerb test suite.

Env vars must be set at module load time — before app singletons import — because
``app_info_cache``, ``config``, and translation cache paths are created on first import.
Nested conftest files mirror the same bootstrap for alternate collection orders.
"""

import importlib
import importlib.util
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# Project root and src on sys.path (see also pythonpath / importmode in pytest.ini)
# ---------------------------------------------------------------------------
_project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
for _path in (os.path.join(_project_root, "src"), _project_root):
    if _path not in sys.path:
        sys.path.insert(0, _path)

# ---------------------------------------------------------------------------
# Bootstrap temp cache/config before any app singleton import
# ---------------------------------------------------------------------------
_bootstrap_spec = importlib.util.spec_from_file_location(
    "spracherwerb_tests_bootstrap_env",
    os.path.join(os.path.dirname(__file__), "bootstrap_env.py"),
)
_bootstrap_mod = importlib.util.module_from_spec(_bootstrap_spec)
_bootstrap_spec.loader.exec_module(_bootstrap_mod)
_bootstrap_mod.apply()

# tests/ is not a package, so the shared LLM doubles are registered by path.
_fakes_spec = importlib.util.spec_from_file_location(
    "llm_fakes", os.path.join(os.path.dirname(__file__), "llm_fakes.py"))
_fakes_mod = importlib.util.module_from_spec(_fakes_spec)
sys.modules["llm_fakes"] = _fakes_mod
_fakes_spec.loader.exec_module(_fakes_mod)

_shipped_data = os.path.join(_project_root, "src", "Spracherwerb", "data")
_default_blacklist_src = os.path.join(_shipped_data, "blacklist_default.enc")
_config_example_src = os.path.join(_shipped_data, "config_example.json")


def repoint_singleton_bindings(monkeypatch, singleton) -> None:
    """Repoint every module-level binding of *singleton*'s class to it.

    A module doing ``from Spracherwerb.config import config`` at import time holds its
    own reference, so patching the source module alone would leave it on an
    instance that is never reset between tests, or that writes outside this
    test's directory. Sweeping sys.modules covers all of them: the app's
    modules, the test modules, and aliases (``import config as
    app_config``).

    Matching by type also covers a module first imported during an earlier
    test, which is still bound to that test's instance. A reference copied onto
    an instance attribute (``self.config = config``) is out of reach; its owner
    has to be rebuilt.
    """
    for module in list(sys.modules.values()):
        try:
            names = [name for name, value in list(vars(module).items())
                     if type(value) is type(singleton)]
        except TypeError:  # not every sys.modules entry has a __dict__
            continue
        for name in names:
            monkeypatch.setattr(module, name, singleton)


def pytest_addoption(parser):
    parser.addoption(
        "--disable-tts",
        action="store_true",
        default=False,
        help="Disable TTS functionality for testing",
    )


def _write_isolated_config(configs_dir: Path, backup_dir: Path) -> None:
    """Copy config_example.json into *configs_dir* with test-safe paths."""
    config_dest = configs_dir / "config.json"
    shutil.copy(_config_example_src, config_dest)
    with open(config_dest, "r", encoding="utf-8") as handle:
        payload = json.load(handle)
    payload["backup_dir"] = str(backup_dir)
    payload["ignore_missing_api_keys"] = True
    with open(config_dest, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=4)


@pytest.fixture(autouse=True)
def isolated_singletons(tmp_path, monkeypatch, request):
    """Point app singletons at a fresh per-test temp directory."""
    cache_dir = tmp_path / "cache"
    configs_dir = tmp_path / "configs"
    backup_dir = tmp_path / "backup"
    cache_dir.mkdir()
    configs_dir.mkdir()
    backup_dir.mkdir()
    _write_isolated_config(configs_dir, backup_dir)

    monkeypatch.setenv("SPRACHERWERB_APP_DATA_DIR", str(tmp_path / "app_data"))
    monkeypatch.setenv("SPRACHERWERB_CACHE_DIR", str(cache_dir))
    monkeypatch.setenv("SPRACHERWERB_CONFIGS_DIR", str(configs_dir))
    monkeypatch.setenv("SPRACHERWERB_KEY_BACKUP_DIR", str(tmp_path / "key_backup"))

    # The encryptor caches key material and passphrases per (service, app) for
    # the life of the process, so material written by one test would answer
    # another's read. The fake keyring is emptied for the same reason: each test
    # gets a fresh cache directory, and a passphrase left behind by an earlier
    # test would look like "keys existed here once" and block key generation.
    from lib.encryptor import clear_key_store_cache

    clear_key_store_cache()
    _bootstrap_mod.install_fake_keyring().clear()

    cache_module = importlib.import_module("Spracherwerb.persistence.app_info_cache")
    config_module = importlib.import_module("Spracherwerb.config")

    repoint_singleton_bindings(monkeypatch, cache_module.AppInfoCache())

    config_instance = config_module.Config()
    config_instance.backup_dir = str(backup_dir)
    config_instance.ignore_missing_api_keys = True
    if request.config.getoption("--disable-tts"):
        config_instance.disable_tts = True
    repoint_singleton_bindings(monkeypatch, config_instance)

    # The shipped default stays readable but cannot be overwritten by a test.
    from Spracherwerb import blacklist

    monkeypatch.setattr(blacklist.Blacklist, "_items", [])
    monkeypatch.setattr(blacklist.Blacklist, "_mode", blacklist.DEFAULT_MODE)
    default_blacklist = tmp_path / "blacklist_default.enc"
    shutil.copy(_default_blacklist_src, default_blacklist)
    monkeypatch.setattr(blacklist, "DEFAULT_BLACKLIST_FILE", str(default_blacklist))

    yield


@pytest.fixture(autouse=True)
def fresh_llm_state(isolated_singletons):
    """Reset what the LLM layer keeps process-wide: the client, failure and
    request counts, health cache, request gates and the decrypted API key."""
    from extensions.llm import usage
    from Spracherwerb.llm.llm_config import clear_llm_client
    from Spracherwerb.llm.llm_secrets import forget_cached_api_key

    def reset():
        clear_llm_client()
        usage.reset_usage()
        forget_cached_api_key()

    reset()
    yield
    reset()


@pytest.fixture(scope="session")
def temp_cache_dir():
    """Legacy fixture: session temp dir (prefer ``isolated_singletons`` per test)."""
    import tempfile

    temp_dir = tempfile.mkdtemp(prefix="spracherwerb_tests_legacy_")
    yield Path(temp_dir)
    shutil.rmtree(temp_dir, ignore_errors=True)


@pytest.fixture(scope="session")
def mock_llm():
    from Spracherwerb.llm.llm_adapter import LLM
    from Spracherwerb.config import config

    return LLM.from_config(config)


@pytest.fixture(scope="session")
def mock_gutenberg():
    from extensions.gutenberg import Gutenberg

    return Gutenberg()


@pytest.fixture(scope="session")
def mock_tatoeba():
    from extensions.tatoeba import Tatoeba

    return Tatoeba()


@pytest.fixture(scope="session")
def mock_wiktionary():
    from extensions.wiktionary import Wiktionary

    return Wiktionary()


@pytest.fixture(scope="session")
def mock_opensubtitles():
    from extensions.opensubtitles import OpenSubtitles

    return OpenSubtitles()


@pytest.fixture(scope="session")
def mock_librivox():
    from extensions.librivox import LibriVox

    return LibriVox()


@pytest.fixture(scope="session")
def mock_forvo():
    from extensions.forvo import Forvo

    return Forvo()


@pytest.fixture(scope="session")
def mock_wordnet():
    from extensions.wordnet import WordNet

    return WordNet()


@pytest.fixture(scope="session")
def mock_languagetool():
    from extensions.languagetool import LanguageTool

    return LanguageTool()


@pytest.fixture(scope="session")
def mock_wikimedia_commons():
    from extensions.wikimedia_commons import WikimediaCommons

    return WikimediaCommons()


def pytest_sessionfinish(session, exitstatus):
    """Remove disposable TTS artifacts left in tts_output by integration tests,
    and fail the run if any of the user's own files changed during it."""
    from Spracherwerb.tts.output_cleanup import cleanup_default_output_directory

    cleanup_default_output_directory()

    _changed_real_files.extend(_bootstrap_mod.changed_real_files())
    if _changed_real_files:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


_changed_real_files = []


def pytest_terminal_summary(terminalreporter):
    if _changed_real_files:
        terminalreporter.section("USER FILES CHANGED DURING THE TEST RUN", red=True)
        terminalreporter.line("Expected if the app was running at the same time; otherwise isolation failed.")
        for path in _changed_real_files:
            terminalreporter.line(path)
