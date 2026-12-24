"""Where log output goes, and how often a repeated exception is written."""

import io
import logging
import sys
import threading
from pathlib import Path

import pytest

from lib import exception_logging
from lib.logging_setup import get_logger

_ROOT = Path(__file__).resolve().parents[2]


def test_console_output_follows_a_redirected_stderr(monkeypatch):
    """The test bootstrap arranges this, to keep log messages out of the report."""
    logger = get_logger("test_console_output")
    redirected = io.StringIO()
    monkeypatch.setattr(sys, "stderr", redirected)

    logger.info("after the redirection")

    assert "after the redirection" in redirected.getvalue()


def test_every_app_module_logs_to_the_file():
    """A logger from logging.getLogger() has no file handler."""
    bypassing = [
        str(path.relative_to(_ROOT))
        for folder in ("extensions", "src")
        for path in (_ROOT / folder).rglob("*.py")
        if "logging.getLogger(" in path.read_text(encoding="utf-8")
    ]
    assert bypassing == []


class _Records(logging.Handler):
    def __init__(self):
        super().__init__()
        self.records = []

    def emit(self, record):
        self.records.append(record)


@pytest.fixture
def install(monkeypatch):
    """Installs the hooks and returns the list that collects what is logged.
    They are removed afterwards.

    To be called in the test itself: pytest can put its own thread hook in
    place between a fixture and the test.
    """
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)
    logger = logging.Logger("test_exceptions")
    handler = _Records()
    logger.addHandler(handler)

    def install_hooks():
        exception_logging.log_unhandled_exceptions(logger)
        return handler.records

    return install_hooks


def _fail():
    raise ValueError("broken")


def _report(function):
    try:
        function()
    except BaseException:
        sys.excepthook(*sys.exc_info())


def test_an_unhandled_exception_is_logged_with_its_traceback(install):
    records = install()
    _report(_fail)
    assert len(records) == 1
    assert "broken" in records[0].getMessage()
    assert records[0].exc_info[2] is not None


def test_repetitions_are_limited_for_each_place(install):
    records = install()
    for _attempt in range(50):
        _report(_fail)
    # The limit, and one line saying that the rest is left out.
    assert len(records) == exception_logging.REPEAT_LIMIT + 1

    _report(lambda: int("x"))
    assert len(records) == exception_logging.REPEAT_LIMIT + 2


def test_an_exception_in_a_thread_is_logged(install):
    records = install()
    thread = threading.Thread(target=_fail)
    thread.start()
    thread.join()
    assert len(records) == 1


def test_a_thread_that_exits_is_not_logged(install):
    records = install()
    thread = threading.Thread(target=sys.exit)
    thread.start()
    thread.join()
    assert records == []
