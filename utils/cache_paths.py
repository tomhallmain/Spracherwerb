"""Paths of the app's cache files, under app_paths.cache_dir().

SPRACHERWERB_CACHE_DIR relocates them; the test suite sets it to a throwaway
directory so no test reads or writes the user's own files.
"""

import os
from pathlib import Path
from typing import Optional

from utils.app_paths import CACHE_DIR_ENV, cache_dir


def spracherwerb_cache_dir() -> Optional[str]:
    """The override, or None when the cache is in its usual place."""
    return os.environ.get(CACHE_DIR_ENV)


def resolve_cache_file(filename: str) -> str:
    """Absolute path of a file directly in the cache directory."""
    return os.path.join(cache_dir(), filename)


def resolve_cache_subdir(name: str) -> Path:
    """Directory *name* in the cache directory.

    Resolved per call, so it follows SPRACHERWERB_CACHE_DIR whenever that is
    set. Not created here; the caller creates it when it first writes.
    """
    return Path(cache_dir()) / name


class CachePath:
    """Class attribute that resolves to a path under the cache directory on each read.

    ``CACHE_DIR = CachePath('gutenberg')`` and
    ``CACHE_FILE = CachePath('gutenberg', 'books.json')``. A plain ``Path``
    class attribute would be fixed at import, before a test can point
    SPRACHERWERB_CACHE_DIR elsewhere. Assigning the attribute on an instance
    still overrides it for that instance.
    """

    def __init__(self, subdir: str, filename: Optional[str] = None):
        self.subdir = subdir
        self.filename = filename

    def __get__(self, obj, objtype=None) -> Path:
        directory = resolve_cache_subdir(self.subdir)
        return directory / self.filename if self.filename else directory
