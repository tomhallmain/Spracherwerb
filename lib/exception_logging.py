"""Writes exceptions that nothing caught to the log."""

import logging
import sys
import threading
from collections import Counter

from lib.translations import _

#: How often an exception from the same line is logged. A timer or a paint
#: event can raise the same one many times a second.
REPEAT_LIMIT = 5


def log_unhandled_exceptions(logger: logging.Logger) -> None:
    """Log uncaught exceptions of the main thread, Qt slots and other threads."""
    counts: Counter = Counter()
    lock = threading.Lock()

    def log(exc_type, exc, tb) -> None:
        origin = tb
        while origin is not None and origin.tb_next is not None:
            origin = origin.tb_next
        key = (exc_type, origin and origin.tb_frame.f_code.co_filename, origin and origin.tb_lineno)
        with lock:
            counts[key] += 1
            count = counts[key]
        if count > REPEAT_LIMIT:
            return
        logger.error(_("Unhandled exception: {0}").format(exc), exc_info=(exc_type, exc, tb))
        if count == REPEAT_LIMIT:
            logger.error(_("Further exceptions from the same place will not be logged."))

    def on_exception(exc_type, exc, tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
        else:
            log(exc_type, exc, tb)

    def on_thread_exception(args) -> None:
        if not issubclass(args.exc_type, SystemExit):
            log(args.exc_type, args.exc_value, args.exc_traceback)

    sys.excepthook = on_exception
    threading.excepthook = on_thread_exception
