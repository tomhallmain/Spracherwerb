"""BlacklistWindow and its dialogs, against the per-test cache."""

from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QDialog, QMessageBox

import Spracherwerb.ui.blacklist_window as window_module
from Spracherwerb.blacklist import Blacklist, BlacklistItem, BlacklistMode
from Spracherwerb.ui.blacklist_window import BlacklistItemDialog, BlacklistTestDialog, BlacklistWindow
from lib.translations import _


@pytest.fixture(autouse=True)
def boxes(monkeypatch):
    """Titles of the message boxes shown; *answer* is what questions return."""
    shown = SimpleNamespace(titles=[], answer=QMessageBox.Yes)

    def show(_parent, title, *_args):
        shown.titles.append(title)
        return shown.answer

    for name in ("warning", "critical", "question", "information"):
        monkeypatch.setattr(window_module.QMessageBox, name, show)
    return shown


@pytest.fixture
def window(qapp):
    Blacklist.write_default([BlacklistItem("quax"), BlacklistItem("zorp")])
    Blacklist.load()
    widget = BlacklistWindow()
    yield widget
    widget.deleteLater()


def reloaded():
    Blacklist.set_items([])
    Blacklist.load()
    return [(item.string, item.enabled) for item in Blacklist.items()]


def test_items_are_shown_only_after_confirming(window, boxes):
    boxes.answer = QMessageBox.No
    window.reveal()
    assert window.items_area.isHidden() and window.table.rowCount() == 0
    boxes.answer = QMessageBox.Yes
    window.reveal()
    assert not window.items_area.isHidden() and window.table.rowCount() == 2


def test_the_filter_limits_what_is_shown_and_edited(window):
    window.reveal()
    window.filter_edit.setText("ZOR")
    assert window.table.rowCount() == 1
    window.table.setCurrentCell(0, 0)
    window.toggle_item()
    assert reloaded() == [("quax", True), ("zorp", False)]


def test_removing_an_item_makes_the_list_the_users_own(window):
    window.reveal()
    window.table.setCurrentCell(0, 0)
    window.remove_item()
    assert reloaded() == [("zorp", True)]
    assert not Blacklist.uses_default()


def test_without_a_selection_nothing_changes(window, boxes):
    window.reveal()
    window.toggle_item()
    assert boxes.titles[-1] == _("Blacklist")
    assert Blacklist.uses_default()


def test_editing_replaces_the_item(window, monkeypatch):
    def rename(dialog):
        dialog.item = BlacklistItem("blorp")
        return QDialog.Accepted

    monkeypatch.setattr(BlacklistItemDialog, "exec", rename)
    window.reveal()
    window.table.setCurrentCell(0, 0)
    window.edit_item()
    assert reloaded() == [("blorp", True), ("zorp", True)]


def test_remove_all_and_restore_default(window):
    window.remove_all()
    assert reloaded() == []
    window.restore_default()
    assert reloaded() == [("quax", True), ("zorp", True)]
    assert Blacklist.uses_default()


def test_the_mode_is_saved(window):
    window.mode_combo.setCurrentIndex(window.mode_combo.findData(BlacklistMode.REGENERATE.value))
    Blacklist.load()
    assert Blacklist.mode() is BlacklistMode.REGENERATE


def test_a_failed_import_is_reported_and_changes_nothing(window, boxes, monkeypatch, tmp_path):
    path = tmp_path / "bad.json"
    path.write_text("not json", encoding="utf-8")
    monkeypatch.setattr(window_module.QFileDialog, "getOpenFileName", lambda *_args: (str(path), ""))
    window.import_items()
    assert boxes.titles == [_("Blacklist")]
    assert Blacklist.uses_default() and len(Blacklist.items()) == 2


class TestItemDialog:
    def test_accepts_a_valid_item(self, qapp):
        dialog = BlacklistItemDialog()
        dialog.string_edit.setText(" blorp ")
        dialog.exception_edit.setText("blorping")
        dialog.english_check.setChecked(True)
        dialog.accept()
        assert dialog.result() == QDialog.Accepted
        assert dialog.item == BlacklistItem("blorp", exception_pattern="blorping", english_only=True)

    @pytest.mark.parametrize("text, use_regex", [("", False), ("(", True), ("quax", False)])
    def test_rejects_empty_invalid_and_existing_text(self, qapp, boxes, text, use_regex):
        Blacklist.set_items([BlacklistItem("quax")])
        dialog = BlacklistItemDialog()
        dialog.string_edit.setText(text)
        dialog.regex_check.setChecked(use_regex)
        dialog.accept()
        assert boxes.titles == [_("Invalid Item")]
        assert dialog.result() != QDialog.Accepted


def test_the_test_dialog_names_the_matching_item(qapp):
    Blacklist.set_items([BlacklistItem("quax")])
    dialog = BlacklistTestDialog()
    dialog.input_edit.setPlainText("Ein Quax")
    dialog.run_test()
    assert dialog.result_edit.toPlainText() == _('"{0}" matches "{1}"').format("Ein Quax", "quax")
    dialog.input_edit.setPlainText("Ein Hund")
    dialog.run_test()
    assert dialog.result_edit.toPlainText() == _("Nothing matches.")
