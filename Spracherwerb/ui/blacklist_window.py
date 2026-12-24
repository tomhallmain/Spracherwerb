"""Editor for the blacklist applied to LLM responses and fetched texts."""

import re
from dataclasses import replace
from typing import Optional

from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from lib.multi_display import SmartWindow
from Spracherwerb.blacklist import Blacklist, BlacklistItem, BlacklistMode
from Spracherwerb.ui.app_style import AppStyle
from lib.logging_setup import get_logger
from lib.translations import _, mark_for_translation

logger = get_logger(__name__)

MODES = [
    (mark_for_translation("Reject it and get another"), BlacklistMode.REGENERATE),
    (mark_for_translation("Only write a log entry"), BlacklistMode.LOG_ONLY),
]


class BlacklistItemDialog(QDialog):
    """Adds or edits one item; *item* is the result once accepted."""

    def __init__(self, parent=None, item: Optional[BlacklistItem] = None):
        super().__init__(parent)
        self.setWindowTitle(_("Edit Blacklist Item") if item else _("New Blacklist Item"))
        self.setMinimumWidth(450)
        self._original = item
        self.item = item
        shown = item or BlacklistItem("")

        layout = QFormLayout(self)
        self.string_edit = QLineEdit(shown.string)
        layout.addRow(_("Text:"), self.string_edit)
        self.enabled_check = QCheckBox(_("Enabled"))
        self.enabled_check.setChecked(shown.enabled)
        layout.addRow(self.enabled_check)
        self.regex_check = QCheckBox(_("Regular expression (* stands for any text)"))
        self.regex_check.setChecked(shown.use_regex)
        layout.addRow(self.regex_check)
        self.word_boundary_check = QCheckBox(_("Match only at the start of a word"))
        self.word_boundary_check.setChecked(shown.use_word_boundary)
        layout.addRow(self.word_boundary_check)
        self.space_check = QCheckBox(_("Let spaces match punctuation or nothing"))
        self.space_check.setChecked(shown.use_space_as_optional_nonword)
        layout.addRow(self.space_check)
        self.english_check = QCheckBox(_("Check English passages only"))
        self.english_check.setChecked(shown.english_only)
        layout.addRow(self.english_check)
        self.exception_edit = QLineEdit(shown.exception_pattern or "")
        self.exception_edit.setToolTip(_("Text that also matches this regular expression is let through."))
        layout.addRow(_("Exception:"), self.exception_edit)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def accept(self):
        string = self.string_edit.text().strip()
        if not string:
            QMessageBox.warning(self, _("Invalid Item"), _("The text must not be empty."))
            return
        try:
            item = BlacklistItem(
                string,
                enabled=self.enabled_check.isChecked(),
                use_regex=self.regex_check.isChecked(),
                use_word_boundary=self.word_boundary_check.isChecked(),
                use_space_as_optional_nonword=self.space_check.isChecked(),
                exception_pattern=self.exception_edit.text().strip() or None,
                english_only=self.english_check.isChecked(),
            )
        except re.error as e:
            QMessageBox.warning(self, _("Invalid Item"), _("Not a valid regular expression: {0}").format(e))
            return
        renamed = self._original is None or self._original.string != item.string
        if renamed and any(other.string == item.string for other in Blacklist.items()):
            QMessageBox.warning(self, _("Invalid Item"), _("The blacklist already has an item with this text."))
            return
        self.item = item
        super().accept()


class BlacklistTestDialog(QDialog):
    """Shows what in a text matches the current list."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(_("Test Blacklist"))
        self.resize(520, 420)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(_("Text to test:")))
        self.input_edit = QPlainTextEdit()
        layout.addWidget(self.input_edit)
        self.test_button = QPushButton(_("Test"))
        self.test_button.clicked.connect(self.run_test)
        layout.addWidget(self.test_button)
        self.result_edit = QPlainTextEdit()
        self.result_edit.setReadOnly(True)
        layout.addWidget(self.result_edit)

    def run_test(self):
        matches = Blacklist.find_matches(self.input_edit.toPlainText())
        lines = [_('"{0}" matches "{1}"').format(text, item) for text, item in matches.items()]
        self.result_edit.setPlainText("\n".join(lines) or _("Nothing matches."))


class BlacklistWindow(SmartWindow):
    """The items stay hidden until the user asks for them. Each change is
    saved at once."""

    def __init__(self, parent=None):
        super().__init__(persistent_parent=parent, title=_("Blacklist"), geometry="800x600")
        self.setMinimumSize(600, 400)
        self.setStyleSheet(AppStyle.get_global_stylesheet())
        self.setPalette(AppStyle.apply_theme_to_palette(self.palette()))
        self._shown_items = []

        layout = QVBoxLayout(self)
        mode_row = QHBoxLayout()
        mode_row.addWidget(QLabel(_("When a text matches:")))
        self.mode_combo = QComboBox()
        for label, mode in MODES:
            self.mode_combo.addItem(_(label), mode.value)
        self.mode_combo.setCurrentIndex(self.mode_combo.findData(Blacklist.mode().value))
        self.mode_combo.currentIndexChanged.connect(self._change_mode)
        mode_row.addWidget(self.mode_combo, 1)
        layout.addLayout(mode_row)

        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        self.add_button, self.import_button, self.export_button, self.test_button, \
            self.default_button, self.clear_button = self._add_buttons(layout, [
                (_("Add..."), self.add_item),
                (_("Import..."), self.import_items),
                (_("Export..."), self.export_items),
                (_("Test..."), self.open_test_dialog),
                (_("Restore Default"), self.restore_default),
                (_("Remove All"), self.remove_all),
            ])

        self.reveal_button = QPushButton(_("Show Items"))
        self.reveal_button.clicked.connect(self.reveal)
        layout.addWidget(self.reveal_button)

        self.items_area = QWidget()
        items_layout = QVBoxLayout(self.items_area)
        items_layout.setContentsMargins(0, 0, 0, 0)
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText(_("Filter"))
        self.filter_edit.textChanged.connect(self._fill_table)
        items_layout.addWidget(self.filter_edit)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels([_("Text"), _("Enabled"), _("Exception")])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.cellDoubleClicked.connect(lambda _row, _column: self.edit_item())
        items_layout.addWidget(self.table)
        self.edit_button, self.toggle_button, self.remove_button = self._add_buttons(items_layout, [
            (_("Edit..."), self.edit_item),
            (_("Enable or Disable"), self.toggle_item),
            (_("Remove"), self.remove_item),
        ])
        layout.addWidget(self.items_area, 1)
        self.items_area.hide()
        # Takes the free space while the items are hidden.
        layout.addStretch()
        self._refresh()

    @staticmethod
    def _add_buttons(layout, specs):
        row = QHBoxLayout()
        buttons = []
        for label, slot in specs:
            button = QPushButton(label)
            # clicked passes a bool that the slots do not take.
            button.clicked.connect(lambda _checked=False, call=slot: call())
            row.addWidget(button)
            buttons.append(button)
        layout.addLayout(row)
        return buttons

    # -- Display ------------------------------------------------------------

    def _refresh(self):
        lines = [_("Items: {0}").format(len(Blacklist.items()))]
        if Blacklist.uses_default():
            lines.append(_("This is the default list. Any change makes it your own."))
        self.status_label.setText("\n".join(lines))
        self.default_button.setEnabled(not Blacklist.uses_default() or not Blacklist.items())
        if not self.items_area.isHidden():
            self._fill_table()

    def _fill_table(self, *_args):
        wanted = self.filter_edit.text().strip().lower()
        self._shown_items = [item for item in Blacklist.items() if wanted in item.string.lower()]
        self.table.setRowCount(len(self._shown_items))
        for row, item in enumerate(self._shown_items):
            cells = (item.string, _("Yes") if item.enabled else _("No"), item.exception_pattern or "")
            for column, text in enumerate(cells):
                self.table.setItem(row, column, QTableWidgetItem(text))

    def reveal(self):
        if not self._confirm(
                _("Show Items"),
                _("The list contains offensive and disturbing terms. Show them?")):
            return
        self.reveal_button.hide()
        self.items_area.show()
        self._fill_table()

    def _selected_item(self) -> Optional[BlacklistItem]:
        row = self.table.currentRow()
        if 0 <= row < len(self._shown_items):
            return self._shown_items[row]
        QMessageBox.information(self, _("Blacklist"), _("Select an item first."))
        return None

    def _confirm(self, title, text) -> bool:
        return QMessageBox.question(
            self, title, text, QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes

    # -- Changes ------------------------------------------------------------

    def _apply(self, change, *args) -> bool:
        """Run *change*, which alters or stores the list, and show the result."""
        try:
            change(*args)
            return True
        except Exception as e:
            logger.error(_("Changing the blacklist failed: {0}").format(e))
            QMessageBox.critical(
                self, _("Blacklist"), _("The change failed or could not be saved: {0}").format(e))
            return False
        finally:
            self._refresh()

    def _store(self, *items: BlacklistItem, replaced: Optional[str] = None):
        def change():
            if replaced is not None:
                Blacklist.remove(replaced)
            Blacklist.add(*items)
            Blacklist.save()
        return self._apply(change)

    def _change_mode(self, _index):
        self._apply(Blacklist.set_mode, BlacklistMode(self.mode_combo.currentData()))

    def add_item(self):
        dialog = BlacklistItemDialog(self)
        if dialog.exec() == QDialog.Accepted:
            self._store(dialog.item)

    def edit_item(self):
        item = self._selected_item()
        if item is None:
            return
        dialog = BlacklistItemDialog(self, item)
        if dialog.exec() == QDialog.Accepted and dialog.item != item:
            self._store(dialog.item, replaced=item.string)

    def toggle_item(self):
        item = self._selected_item()
        if item is not None:
            row = self.table.currentRow()
            self._store(replace(item, enabled=not item.enabled))
            self.table.setCurrentCell(row, 0)

    def remove_item(self):
        item = self._selected_item()
        if item is not None and self._confirm(_("Remove"), _("Remove this item?\n\n{0}").format(item.string)):
            self._store(replaced=item.string)

    def remove_all(self):
        if self._confirm(
                _("Remove All"),
                _("Remove all items? Texts are then not filtered. This cannot be undone.")):
            def change():
                Blacklist.set_items([])
                Blacklist.save()
            self._apply(change)

    def restore_default(self):
        if Blacklist.uses_default() or self._confirm(
                _("Restore Default"),
                _("Replace your list with the default one? Your own items are lost unless you export them first.")):
            self._apply(Blacklist.restore_default)

    def import_items(self):
        path, _filter = QFileDialog.getOpenFileName(
            self, _("Import Blacklist"), "", _("Blacklist files") + " (*.csv *.json *.txt)")
        if not path:
            return
        count = 0

        def change():
            nonlocal count
            count = Blacklist.import_file(path)
            if count:
                Blacklist.save()
        if self._apply(change):
            QMessageBox.information(self, _("Import Blacklist"), _("Items imported: {0}").format(count))

    def export_items(self):
        path, _filter = QFileDialog.getSaveFileName(
            self, _("Export Blacklist"), "blacklist.json", "JSON (*.json);;CSV (*.csv);;TXT (*.txt)")
        if not path:
            return
        try:
            Blacklist.export_file(path)
        except OSError as e:
            QMessageBox.critical(
                self, _("Export Blacklist"), _("The file could not be written: {0}").format(e))

    def open_test_dialog(self):
        BlacklistTestDialog(self).exec()
