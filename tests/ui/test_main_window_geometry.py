"""Saving and restoring a main window's geometry through the store it is given."""

from PySide6.QtGui import QCloseEvent

from lib.multi_display import SmartMainWindow
from lib.position_data import PositionData


class FakeStore:
    def __init__(self, position=None):
        self.position = position
        self.calls = []

    def get_display_position(self):
        return self.position

    def set_display_position(self, window):
        self.calls.append("position")

    def set_virtual_screen_info(self, window):
        self.calls.append("screen")

    def store(self):
        self.calls.append("store")


def test_closing_saves_to_the_store(qapp):
    store = FakeStore()
    SmartMainWindow(geometry_store=store).closeEvent(QCloseEvent())
    assert store.calls == ["position", "screen", "store"]


def test_a_saved_position_is_restored(qapp):
    screen = qapp.primaryScreen().geometry()
    window = SmartMainWindow(
        geometry_store=FakeStore(PositionData(screen.x() + 10, screen.y() + 20, 400, 300)))
    window.restore_window_geometry()
    geometry = window.geometry()
    assert (geometry.width(), geometry.height()) == (400, 300)


def test_a_window_without_a_store_opens_and_closes(qapp):
    window = SmartMainWindow()
    window.restore_window_geometry()
    window.closeEvent(QCloseEvent())


def test_the_app_cache_can_be_the_store():
    from Spracherwerb.persistence.app_info_cache import app_info_cache

    for name in ("get_display_position", "set_display_position", "set_virtual_screen_info", "store"):
        assert callable(getattr(app_info_cache, name))
