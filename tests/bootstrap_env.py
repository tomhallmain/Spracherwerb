"""
Test environment bootstrap (cache/config paths, offscreen Qt, fake keyring).

Called at import time from ``tests/conftest.py`` and nested ``conftest.py`` files
so env vars exist before the app singletons load. Safe to call multiple times;
only the first call creates temp dirs. The directories are assigned even when
the shell already defines them, since an inherited value could be a real one.
"""

from __future__ import annotations

import atexit
import importlib
import importlib.util
import json
import logging
import os
import shutil
import sys
import tempfile
from pathlib import Path

_applied = False
_cleanup_tmp: str | None = None
_fake_keyring: "_FakeKeyring | None" = None
_real_files_before: "dict[str, tuple] | None" = None


class _FakeKeyring:
    """In-memory stand-in for the OS credential store."""

    def __init__(self):
        self._store = {}

    def get_password(self, service_name, key):
        return self._store.get((service_name, key))

    def set_password(self, service_name, key, value):
        self._store[(service_name, key)] = value

    def delete_password(self, service_name, key):
        # The real backends raise when the entry is absent, and the encryptor's
        # quiet-delete helpers rely on that.
        if (service_name, key) not in self._store:
            raise Exception(f"No such password: {service_name}:{key}")
        del self._store[(service_name, key)]

    def clear(self):
        self._store.clear()


def install_fake_keyring() -> "_FakeKeyring":
    """Point ``lib.encryptor`` at an in-memory credential store.

    Anything that encrypts or decrypts reaches ``lib/encryptor.py``, which
    talks to the real Windows Credential Manager / macOS keychain / Secret
    Service. Tests write their cache to a temp directory, but the *keys* for it
    would go to the live store -- and because key material is consolidated into
    a key store file, the first test to touch it would migrate the real
    keychain items into a per-test temp directory and then DELETE THE
    ORIGINALS, destroying the developer's key material along with access to
    their real ``app_info_cache.enc``.

    Installed here rather than through a fixture so there is no window, however
    brief, in which a test can reach the real store.
    """
    global _fake_keyring
    if _fake_keyring is None:
        encryptor_module = importlib.import_module("lib.encryptor")

        _fake_keyring = _FakeKeyring()
        encryptor_module.keyring = _fake_keyring
    return _fake_keyring


def _pin_key_backup_dir() -> None:
    """Keep automatic key backups inside the throwaway test tree.

    The encryptor takes an off-drive backup after every key store write, and
    with no destination set it picks the first writable external drive it finds
    -- the developer's actual USB stick.
    """
    os.environ["SPRACHERWERB_KEY_BACKUP_DIR"] = os.path.join(
        os.environ["SPRACHERWERB_CACHE_DIR"], "key_backup")


def _pin_log_dir() -> None:
    """Keep log files inside the throwaway test tree.

    Loggers open their file at first import, and the log directory's cleanup
    deletes old files, so an unpinned run writes into, and prunes, the
    developer's own log directory.
    """
    os.environ["SPRACHERWERB_LOG_DIR"] = os.path.join(
        os.environ["SPRACHERWERB_CACHE_DIR"], "logs")


def _real_user_files() -> "dict[str, tuple]":
    """(size, mtime) of the user's own files, by path: in the repo (with the
    shipped data files), and in the app data and translations directories as they are without the overrides."""
    root = Path(__file__).resolve().parent.parent
    files = [*root.glob("app_info_cache.*"), root / "learning_memory"]
    folders = [root / "configs", root / "library_data" / "data", root / "cache",
               root / "src" / "Spracherwerb" / "data",
               root / "tts_output", *_real_user_dirs]
    for folder in folders:
        files += folder.rglob("*")
    found = {}
    for path in files:
        try:
            if path.is_file():
                stat = path.stat()
                found[str(path)] = (stat.st_size, stat.st_mtime_ns)
        except OSError:
            continue
    return found


def _find_real_user_dirs() -> "list[Path]":
    """Called before the overrides are set. app_paths is loaded from its file as
    a separate copy, so the one the app uses is first imported after them."""
    spec = importlib.util.spec_from_file_location(
        "spracherwerb_tests_real_app_paths",
        Path(__file__).resolve().parent.parent / "lib" / "app_paths.py")
    app_paths = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(app_paths)
    app_data = Path(app_paths.app_data_dir())
    dirs = [app_data / "configs", app_data / "cache"]
    try:
        import appdirs
        dirs.append(Path(appdirs.user_cache_dir("Spracherwerb", "Spracherwerb")) / "translations")
    except ImportError:
        pass
    return dirs


_real_user_dirs: "list[Path]" = []


def changed_real_files() -> "list[str]":
    """The user's own files created, changed or removed since apply()."""
    if _real_files_before is None:
        return []
    after = _real_user_files()
    return sorted(path for path in _real_files_before.keys() | after.keys()
                  if _real_files_before.get(path) != after.get(path))


def apply() -> None:
    global _applied, _cleanup_tmp, _real_user_dirs, _real_files_before
    if _applied:
        return
    _real_user_dirs = _find_real_user_dirs()
    _real_files_before = _real_user_files()

    project_root = Path(__file__).resolve().parent.parent
    config_example = project_root / "src" / "Spracherwerb" / "data" / "config_example.json"

    _cleanup_tmp = tempfile.mkdtemp(prefix="spracherwerb_tests_")
    os.environ["SPRACHERWERB_APP_DATA_DIR"] = os.path.join(_cleanup_tmp, "app_data")
    os.environ["SPRACHERWERB_CACHE_DIR"] = os.path.join(_cleanup_tmp, "cache")
    os.environ["SPRACHERWERB_CONFIGS_DIR"] = os.path.join(_cleanup_tmp, "configs")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.makedirs(os.environ["SPRACHERWERB_CACHE_DIR"], exist_ok=True)
    os.makedirs(os.environ["SPRACHERWERB_CONFIGS_DIR"], exist_ok=True)
    backup_dir = os.path.join(os.environ["SPRACHERWERB_CACHE_DIR"], "backup")
    os.makedirs(backup_dir, exist_ok=True)
    config_dest = os.path.join(os.environ["SPRACHERWERB_CONFIGS_DIR"], "config.json")
    shutil.copy(config_example, config_dest)
    # An error here must stop the run: the example's own backup_dir is a
    # path in the user's home directory.
    with open(config_dest, "r", encoding="utf-8") as handle:
        payload = json.load(handle)
    payload["backup_dir"] = backup_dir
    payload["ignore_missing_api_keys"] = True
    with open(config_dest, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=4)
    atexit.register(shutil.rmtree, _cleanup_tmp, True)
    # Runs before the rmtree: Windows cannot delete a log file that is open.
    atexit.register(logging.shutdown)
    _applied = True
    _pin_key_backup_dir()
    _pin_log_dir()
    _follow_captured_stderr()
    install_fake_keyring()
    # A second guard behind the overrides: with no user files under REPO_ROOT,
    # a test that gets past them has nothing to move.
    importlib.import_module("lib.app_paths").REPO_ROOT = os.path.join(_cleanup_tmp, "no_repo")
    # The one shipped file the app can write. Pinned here too for code running
    # outside a test: session fixtures, and threads that outlive their test.
    importlib.import_module("Spracherwerb.blacklist").DEFAULT_BLACKLIST_FILE = os.path.join(
        _cleanup_tmp, "blacklist_default.enc")
    _load_singletons()


class _ConsoleHandler(logging.StreamHandler):
    """Writes to the sys.stderr of the moment."""

    @property
    def stream(self):
        return sys.stderr

    @stream.setter
    def stream(self, value):
        """StreamHandler assigns this; it always comes from sys."""


def _follow_captured_stderr() -> None:
    """Make every console log handler follow pytest's output capture.

    A handler keeps the stderr it finds when its module is first imported.
    pytest does not capture output while it imports the conftest files of
    subfolders, so a logger created there would print into the test report.
    Must run before other project modules import get_logger.
    """
    logging_setup = importlib.import_module("lib.logging_setup")
    create_logger = logging_setup.get_logger

    def adapt(logger):
        for handler in logger.handlers:
            if type(handler) is logging.StreamHandler:
                handler.__class__ = _ConsoleHandler
        return logger

    adapt(logging_setup.root_logger)
    logging_setup.get_logger = lambda module_name: adapt(create_logger(module_name))


def _load_singletons() -> None:
    """Create the config and cache singletons now, and stop the run if either
    is outside the throwaway tree."""
    config = importlib.import_module("Spracherwerb.config").config
    cache = importlib.import_module("Spracherwerb.persistence.app_info_cache").app_info_cache
    for path in (config.config_path, cache._cache_loc, cache._json_loc):
        if not os.path.abspath(path).startswith(os.path.abspath(_cleanup_tmp) + os.sep):
            raise RuntimeError(f"Tests would use a file outside the test tree: {path}")


def project_root() -> str:
    return str(Path(__file__).resolve().parent.parent)
