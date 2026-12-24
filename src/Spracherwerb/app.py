"""Starts the application."""

import sys

from PySide6.QtWidgets import QApplication

from lib.exception_logging import log_unhandled_exceptions
from lib.logging_setup import get_logger
from lib.translations import _
from Spracherwerb.config import config
from Spracherwerb.persistence.app_info_cache import app_info_cache
from Spracherwerb.ui.app_style import AppStyle
from Spracherwerb.ui.main_window import MainWindow

logger = get_logger(__name__)


def _store_cache_on_quit() -> None:
    try:
        app_info_cache.store()
    except Exception as e:
        logger.error(_("Error storing app_info_cache on application quit: {0}").format(e))


def main() -> int:
    log_unhandled_exceptions(logger)
    logger.info(_("Starting with the settings in {0}").format(config.config_path))
    try:
        app_info_cache.load()
    except Exception as e:
        logger.warning(_("Error loading app_info_cache at startup: {0}").format(e))

    app = QApplication(sys.argv)
    app.aboutToQuit.connect(_store_cache_on_quit)
    app.setStyleSheet(AppStyle.get_global_stylesheet())
    app.setPalette(AppStyle.apply_theme_to_palette(app.palette()))

    window = MainWindow()
    window.show()
    exit_code = app.exec()
    logger.info(_("Closed with exit code {0}").format(exit_code))
    return exit_code
