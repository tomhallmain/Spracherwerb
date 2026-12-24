"""Where Spracherwerb's files live.

Per-user data sits in one app data dir, ``%APPDATA%\\spracherwerb`` on Windows
and ``~/.local/share/spracherwerb`` elsewhere, holding ``configs/`` (config.json,
Piper voices), ``cache/`` and ``logs/``. SPRACHERWERB_APP_DATA_DIR relocates all of it;
SPRACHERWERB_CONFIGS_DIR, SPRACHERWERB_CACHE_DIR and SPRACHERWERB_LOG_DIR
relocate one part. Shipped read-only files resolve through data_path(), those
outside the package through resource_path().

User files found in the repo move in when configs_dir() or cache_dir() is first
called. An existing file is never overwritten, and nothing moves while an
override is set. Imports nothing else from ``lib`` at load time: the logger
resolves its directory here.
"""

import glob
import os
import shutil
import sys
import threading

APP_DIR_NAME = "spracherwerb"

RESOURCE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Where user files are looked for when moving them.
REPO_ROOT = RESOURCE_ROOT
_PACKAGE_DIR = os.path.join(RESOURCE_ROOT, "src", "Spracherwerb")

APP_DATA_DIR_ENV = "SPRACHERWERB_APP_DATA_DIR"
CONFIGS_DIR_ENV = "SPRACHERWERB_CONFIGS_DIR"
CACHE_DIR_ENV = "SPRACHERWERB_CACHE_DIR"
LOG_DIR_ENV = "SPRACHERWERB_LOG_DIR"
# LOG_DIR_ENV is not among them, since no logs are moved.
_OVERRIDE_ENVS = (APP_DATA_DIR_ENV, CONFIGS_DIR_ENV, CACHE_DIR_ENV)

_LIBRARY_DATA_DIR = "library_data"
_LEGACY_CONFIGS = "configs"
_LEGACY_LIBRARY_DATA = os.path.join("library_data", "data")
# Entries of the two folders above that stay: shipped files, and the backup
# folder, which backup_dir in config.json can name.
_STAYING = ("config_example.json", "blacklist_default.enc", "blacklist_default.enc.bak", "backup")

# (pattern relative to REPO_ROOT, subdir of the cache dir or "" for its root)
_LEGACY_CACHE_PATTERNS = (
    ("app_info_cache.enc*", ""),
    ("app_info_cache.json", ""),
    ("learning_memory", ""),
    (os.path.join("cache", "*"), ""),
    (os.path.join("tts_output", "*"), "tts_output"),
)

_migrated = set()
_migrate_lock = threading.Lock()


def _logger():
    from lib.logging_setup import get_logger
    return get_logger(__name__)


def resource_path(*parts: str) -> str:
    """Absolute path of a file shipped with the app, from the repo root."""
    return os.path.join(RESOURCE_ROOT, *parts)


def data_path(*parts: str) -> str:
    """Absolute path of a file in the package's data folder."""
    return os.path.join(_PACKAGE_DIR, "data", *parts)


def app_data_dir() -> str:
    """Root of the per-user app data dir; not created here."""
    override = os.environ.get(APP_DATA_DIR_ENV)
    if override:
        return override
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Roaming")
    else:
        base = os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, APP_DIR_NAME)


def configs_dir() -> str:
    """config.json and other files the user supplies; created on first use."""
    path = os.environ.get(CONFIGS_DIR_ENV) or os.path.join(app_data_dir(), "configs")
    os.makedirs(path, exist_ok=True)
    _migrate_once("configs", _migrate_configs, path)
    return path


def cache_dir() -> str:
    """Files the app writes for itself; created on first use."""
    path = os.environ.get(CACHE_DIR_ENV) or os.path.join(app_data_dir(), "cache")
    os.makedirs(path, exist_ok=True)
    _migrate_once("cache", _migrate_cache, path)
    return path


def logs_dir() -> str:
    """Log files; created on first use."""
    path = os.environ.get(LOG_DIR_ENV) or os.path.join(app_data_dir(), "logs")
    os.makedirs(path, exist_ok=True)
    return path


def follow_move(path: str) -> str:
    """The new location of *path* if it names a file or folder that was moved
    out of the repo, else *path*. For paths written in config.json."""
    if os.path.exists(path):
        return path
    configs = configs_dir()
    for legacy, target in ((_LEGACY_CONFIGS, configs),
                           (_LEGACY_LIBRARY_DATA, os.path.join(configs, _LIBRARY_DATA_DIR))):
        legacy_dir = os.path.normcase(os.path.join(REPO_ROOT, legacy)) + os.sep
        absolute = os.path.abspath(path)
        if os.path.normcase(absolute).startswith(legacy_dir):
            moved = os.path.join(target, absolute[len(legacy_dir):])
            if os.path.exists(moved):
                return moved
    return path


def _migrate_once(key: str, migrate, target: str) -> None:
    with _migrate_lock:
        if key in _migrated:
            return
        _migrated.add(key)
        # Under an override the target is a scratch or test dir, and the repo's
        # files must stay where they are.
        if any(os.environ.get(name) for name in _OVERRIDE_ENVS):
            return
        try:
            migrate(target)
        except Exception as e:
            from lib.translations import _
            _logger().error(_("Moving files into {0} failed: {1}").format(target, e))


def _migrate_configs(target: str) -> None:
    for legacy, destination in ((_LEGACY_CONFIGS, target),
                                (_LEGACY_LIBRARY_DATA, os.path.join(target, _LIBRARY_DATA_DIR))):
        for source in _matches(os.path.join(legacy, "*")):
            if os.path.basename(source) not in _STAYING:
                _move(source, os.path.join(destination, os.path.basename(source)))


def _migrate_cache(target: str) -> None:
    for pattern, subdir in _LEGACY_CACHE_PATTERNS:
        for source in _matches(pattern):
            _move(source, os.path.join(target, subdir, os.path.basename(source)))


def _matches(pattern: str) -> list:
    return sorted(glob.glob(os.path.join(glob.escape(REPO_ROOT), pattern)))


def _move(source: str, destination: str) -> None:
    """Move *source* to *destination*. An existing file there wins and *source*
    stays; an existing folder is merged into, file by file."""
    from lib.translations import _

    try:
        if not os.path.lexists(destination):
            os.makedirs(os.path.dirname(destination), exist_ok=True)
            shutil.move(source, destination)
            _logger().info(_("Moved {0} to {1}").format(source, destination))
        elif os.path.isdir(source) and os.path.isdir(destination):
            for name in sorted(os.listdir(source)):
                _move(os.path.join(source, name), os.path.join(destination, name))
            if not os.listdir(source):
                os.rmdir(source)
        else:
            _logger().warning(_("Not moving {0}: {1} already exists").format(source, destination))
    except OSError as e:
        _logger().error(_("Could not move {0} to {1}: {2}").format(source, destination, e))
