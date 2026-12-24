from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QTableWidget,
                             QTableWidgetItem, QPushButton, QLineEdit, QLabel,
                             QComboBox, QHeaderView, QMessageBox, QSizePolicy,
                             QFileDialog)
from PySide6.QtCore import Qt, QDateTime, Signal, QSize
from PySide6.QtGui import QShortcut, QKeySequence
import csv
import os
from datetime import datetime

from lib.multi_display import SmartWindow
from Spracherwerb.persistence.app_info_cache import app_info_cache
from Spracherwerb.config import config
from lib.language import Language
from Spracherwerb.globals import TranslationSortOrder
from lib.logging_setup import get_logger
from lib.translations import _
from Spracherwerb.vocabulary.translation_data_manager import TranslationDataManager
from Spracherwerb.vocabulary import translation_import
from Spracherwerb.vocabulary import translation_listing
from Spracherwerb.ui.translation_dialog import TranslationDialog

logger = get_logger(__name__)


class TranslationsWindow(SmartWindow):
    SORT_CACHE_KEY = "translations_sort_order"
    PAGE_SIZE = 200

    def __init__(self, parent=None, **kwargs):
        super().__init__(persistent_parent=parent, title=_("Translation Notes"), geometry="800x600", **kwargs)
        self.setMinimumSize(800, 600)

        # Initialize data manager
        self.data_manager = TranslationDataManager()

        # Initialize translations data
        self.translations = []
        # Indices into self.translations for the active view (all of them,
        # or a search-filtered subset), and which page of that view is shown.
        self.current_view = []
        self.current_page = 0
        self.load_translations()
        
        # Main layout on self (SmartWindow is QWidget, no setCentralWidget)
        layout = QVBoxLayout(self)
        
        # Create language display
        language_layout = QHBoxLayout()
        self.source_language_label = QLabel(_("Source: {0}").format(Language.get_language_name(config.source_language)))
        self.target_language_label = QLabel(_("Target: {0}").format(Language.get_language_name(config.target_language)))
        language_layout.addWidget(self.source_language_label)
        language_layout.addWidget(self.target_language_label)
        layout.addLayout(language_layout)
        
        # Create search bar
        search_layout = QHBoxLayout()
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText(_("Search translations..."))
        self.search_input.textChanged.connect(self.filter_translations)
        search_layout.addWidget(self.search_input)
        
        # Create sort combo box
        self.sort_combo = QComboBox()
        self.sort_combo.addItems([
            order.label() for order in TranslationSortOrder.members_in_order()
        ])
        saved_sort_order = TranslationSortOrder.from_cache(
            app_info_cache.get(self.SORT_CACHE_KEY)
        )
        self.sort_combo.blockSignals(True)
        self.sort_combo.setCurrentIndex(saved_sort_order.combo_index())
        self.sort_combo.blockSignals(False)
        self.sort_combo.currentIndexChanged.connect(self.sort_translations)
        search_layout.addWidget(self.sort_combo)
        
        # Import translations button
        self.import_button = QPushButton(_("Import"))
        self.import_button.setToolTip(_(
            "Import translations from a CSV, TSV, plain-text, or Markdown file "
            "into the currently selected language pair. CSV/TSV rows may use "
            "source_text and translated_text columns, or a single "
            "target - source line per row. Plain-text and Markdown files use "
            "one target - source entry per line (spaces around the hyphen are "
            "optional). Other fields (notes, date_added) are optional."
        ))
        self.import_button.clicked.connect(self.import_translations)
        search_layout.addWidget(self.import_button)

        # Add new translation button
        self.add_button = QPushButton(_("Add Translation"))
        self.add_button.clicked.connect(self.add_translation)
        search_layout.addWidget(self.add_button)
        
        layout.addLayout(search_layout)
        
        # Create table
        self.table = QTableWidget()
        self.table.setColumnCount(5)  # Removed date column
        self.table.setHorizontalHeaderLabels(["", _("Source Text"), _("Translated Text"), _("Notes"), ""])
        
        # Set column resize modes
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)  # Edit button
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)  # Source text
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)  # Translated text
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)  # Notes
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeToContents)  # Remove button
        
        # Set row height
        self.table.verticalHeader().setDefaultSectionSize(24)  # Reduced from default
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.Fixed)
        
        self.table.setSortingEnabled(True)
        layout.addWidget(self.table)

        # Pagination controls -- the table only ever holds one page's worth
        # of rows, since populating it with the full translation set (this
        # can run into the thousands) is what was making the window slow to
        # open.
        pagination_layout = QHBoxLayout()
        self.prev_page_button = QPushButton(_("< Previous"))
        self.prev_page_button.clicked.connect(self.go_to_previous_page)
        pagination_layout.addWidget(self.prev_page_button)

        self.page_label = QLabel("")
        self.page_label.setAlignment(Qt.AlignCenter)
        pagination_layout.addWidget(self.page_label, stretch=1)

        self.next_page_button = QPushButton(_("Next >"))
        self.next_page_button.clicked.connect(self.go_to_next_page)
        pagination_layout.addWidget(self.next_page_button)
        layout.addLayout(pagination_layout)

        # Add keyboard shortcut for adding translations
        self.add_shortcut = QShortcut(QKeySequence("Ctrl+Return"), self)
        self.add_shortcut.activated.connect(self.add_translation)
        
        # Populate table with cached sort order
        self.sort_translations()
        
        # Set window flags to ensure it's a proper window
        self.setWindowFlags(Qt.Window)
    
    def load_translations(self):
        """Load translations from file, backfilling any missing date_added stamps."""
        try:
            self.translations = self.data_manager.get_language_pair_with_dates(
                config.source_language,
                config.target_language,
                on_warning=lambda msg: QMessageBox.warning(self, _("Warning"), msg),
            )
            for t in self.translations:
                translation_import.normalize_target_article_fields(
                    t, config.target_language)
        except Exception as e:
            logger.exception(_("Failed to load translations: {0}").format(e))
            QMessageBox.warning(self, _("Error"), _("Failed to load translations: {0}").format(e))
            self.translations = []
    
    def save_translations(self):
        """Save translations to file"""
        try:
            # Convert current translations to save format
            save_translations = []
            for t in self.translations:
                save_t = t.copy()
                save_t['date_added'] = save_t['datetime'].strftime(TranslationDataManager.DATE_ADDED_FORMAT)
                del save_t['datetime']
                save_translations.append(save_t)
            
            # Save using new structured API for the current language pair
            if not self.data_manager.save_language_pair(
                save_translations,
                config.source_language,
                config.target_language
            ):
                # If save failed due to potential data loss, ask user
                reply = QMessageBox.question(
                    self, 
                    _("Confirm Save"),
                    _("Saving these translations would result in significant data loss. Are you sure you want to continue?"),
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No
                )
                
                if reply == QMessageBox.Yes:
                    # Try again with force=True
                    if not self.data_manager.save_language_pair(
                        save_translations,
                        config.source_language,
                        config.target_language,
                        force=True
                    ):
                        QMessageBox.warning(self, _("Error"), _("Failed to save translations even with force option."))
                else:
                    QMessageBox.information(self, _("Save Cancelled"), _("Translation save was cancelled to prevent data loss."))
        except Exception as e:
            logger.exception(_("Failed to save translations: {0}").format(e))
            QMessageBox.warning(self, _("Error"), _("Failed to save translations: {0}").format(e))
    
    def update_language_display(self):
        """Update the language display labels when languages change"""
        self.source_language_label.setText(_("Source: {0}").format(Language.get_language_name(config.source_language)))
        self.target_language_label.setText(_("Target: {0}").format(Language.get_language_name(config.target_language)))
        self.load_translations()  # Reload translations with new language filter
        self.current_page = 0
        self.update_table()
    
    def _translation_display_target(self, t):
        """The target text as shown in the table, with its article prefix if any."""
        return translation_import.format_target_for_display(
            t.get('translated_text', ''),
            t.get('target_article', ''),
            t.get('target_language', config.target_language),
        )

    def _compute_current_view(self):
        """Indices into self.translations for the active search filter.

        Returns every index, in order, when there's no search text; matching
        against the underlying data (not table cells) so search still finds
        entries that aren't on the currently displayed page.
        """
        return translation_listing.compute_search_matches(
            self.translations, self.search_input.text(), config.target_language)

    def update_table(self):
        """Recompute the active view and (re)populate the table with its current page."""
        self.current_view = self._compute_current_view()
        total = len(self.current_view)
        self.current_page, page_count, start, end = translation_listing.paginate(
            total, self.current_page, self.PAGE_SIZE)
        page_indices = self.current_view[start:end]

        self.table.setRowCount(len(page_indices))
        for row, idx in enumerate(page_indices):
            t = self.translations[idx]

            # Edit button
            edit_button = QPushButton(_("Edit"))
            edit_button.setFixedSize(50, 20)  # Smaller button size
            edit_button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            edit_button.setStyleSheet("QPushButton { padding: 0px; margin: 0px; }")
            edit_button.clicked.connect(lambda checked, real_idx=idx: self.edit_translation(real_idx))
            self.table.setCellWidget(row, 0, edit_button)

            # Source text
            source_item = QTableWidgetItem(
                translation_import.format_source_for_display(t['source_text']))
            self.table.setItem(row, 1, source_item)

            # Translated text; optional article prefix when stored separately
            t_item = QTableWidgetItem(self._translation_display_target(t))
            self.table.setItem(row, 2, t_item)

            # Notes
            notes_item = QTableWidgetItem(t.get('notes', ''))
            self.table.setItem(row, 3, notes_item)

            # Remove button
            remove_button = QPushButton(_("Remove"))
            remove_button.setFixedSize(60, 20)  # Smaller button size
            remove_button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            remove_button.setStyleSheet("QPushButton { padding: 0px; margin: 0px; }")
            remove_button.clicked.connect(lambda checked, real_idx=idx: self.remove_translation(real_idx))
            self.table.setCellWidget(row, 4, remove_button)

        self._update_pagination_controls(total, page_count, start, end)

    def _update_pagination_controls(self, total, page_count, start, end):
        """Refresh the page label and enable/disable the prev/next buttons."""
        if total == 0:
            self.page_label.setText(_("No translations"))
        else:
            self.page_label.setText(
                _("Page {0} of {1} ({2}-{3} of {4})").format(
                    self.current_page + 1, page_count, start + 1, end, total)
            )
        self.prev_page_button.setEnabled(self.current_page > 0)
        self.next_page_button.setEnabled(self.current_page < page_count - 1)

    def go_to_previous_page(self):
        if self.current_page > 0:
            self.current_page -= 1
            self.update_table()

    def go_to_next_page(self):
        self.current_page += 1
        self.update_table()
    
    def filter_translations(self):
        """Recompute the view for the current search text and jump back to page 1.

        Matches against the underlying translations (see
        ``_compute_current_view``), not just the rows currently on screen,
        so search still works across pages instead of only within whichever
        page happened to be loaded already.
        """
        self.current_page = 0
        self.update_table()
    
    def sort_translations(self):
        """Sort translations based on selected criteria"""
        sort_order = TranslationSortOrder.from_combo_index(
            self.sort_combo.currentIndex()
        )
        sort_order.apply_to(self.translations)
        app_info_cache.set(self.SORT_CACHE_KEY, sort_order.value)
        self.current_page = 0
        self.update_table()
    
    def add_translation(self):
        """Add a new translation"""
        dialog = TranslationDialog(self)
        if dialog.exec_():
            target_article, translated_text = translation_import.extract_target_article(
                dialog.translated_text, config.target_language)
            new_t = {
                'datetime': datetime.now(),
                'source_text': translation_import.protect_prose_commas(dialog.source_text),
                'translated_text': translated_text,
                'notes': dialog.notes,
                'source_language': config.source_language,
                'target_language': config.target_language
            }
            if target_article:
                new_t['target_article'] = target_article
            self.translations.insert(0, new_t)
            self.current_page = 0
            self.save_translations()
            self.update_table()

    def edit_translation(self, index):
        """Edit an existing translation"""
        dialog = TranslationDialog(self, self.translations[index])
        if dialog.exec_():
            target_article, translated_text = translation_import.extract_target_article(
                dialog.translated_text, config.target_language)
            update = {
                'source_text': translation_import.protect_prose_commas(dialog.source_text),
                'translated_text': translated_text,
                'notes': dialog.notes
            }
            if target_article:
                update['target_article'] = target_article
            else:
                self.translations[index].pop('target_article', None)
            self.translations[index].update(update)
            self.save_translations()
            self.update_table()
    
    def remove_translation(self, index):
        """Remove a translation"""
        translation = self.translations[index]
        source_text = translation_import.format_source_for_display(translation['source_text'])
        target_text = translation_import.format_target_for_display(
            translation.get('translated_text', ''),
            translation.get('target_article', ''),
            translation.get('target_language', config.target_language),
        )
        
        # Truncate texts if they're too long
        max_length = 50
        if len(source_text) > max_length:
            source_text = source_text[:max_length] + "..."
        if len(target_text) > max_length:
            target_text = target_text[:max_length] + "..."
        
        reply = QMessageBox.question(
            self,
            _("Confirm Removal"),
            _("Are you sure you want to remove this translation?\n\n"
              "Source: {0}\n"
              "Target: {1}").format(source_text, target_text),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )
        
        if reply == QMessageBox.Yes:
            del self.translations[index]
            self.save_translations()
            self.update_table()

    # ---- Import ---------------------------------------------------------

    # Map flexible header/key names to canonical translation fields. The
    # source/target language are intentionally not accepted from the imported
    # file: imports always use the language pair currently selected in the
    # window.
    _IMPORT_FIELD_ALIASES = {
        'source_text':      {'source_text', 'source_language', 'source', 'src', 'original', 'from_text', 'original_text', 'from'},
        'translated_text':  {'translated_text', 'target_language', 'translated', 'translation', 'target', 'tgt', 'to_text', 'target_text', 'to'},
        'notes':            {'notes', 'note', 'comment', 'comments', 'remark', 'remarks'},
        'date_added':       {'date_added', 'date', 'added', 'created', 'created_at', 'timestamp'},
    }

    def import_translations(self):
        """Import translations from a CSV, TSV, or plain-text file into the active language pair."""
        source_language = self._coerce_str(getattr(config, 'source_language', ''))
        target_language = self._coerce_str(getattr(config, 'target_language', ''))
        if not source_language or not target_language:
            QMessageBox.warning(
                self,
                _("Import"),
                _("Please select a source and target language before importing.")
            )
            return

        pair_label = (
            f"{Language.get_language_name(source_language)} "
            f"\u2192 {Language.get_language_name(target_language)}"
        )

        file_path, _selected_filter = QFileDialog.getOpenFileName(
            self,
            _("Import Translations"),
            "",
            _("Translation files (*.csv *.tsv *.txt *.md);;"
              "CSV (*.csv);;TSV (*.tsv);;Plain text (*.txt *.md);;All files (*)")
        )
        if not file_path:
            return

        try:
            raw_rows = self._parse_import_file(file_path)
        except Exception as e:
            logger.exception(_("Could not read the import file: {0}").format(e))
            QMessageBox.warning(self, _("Import Failed"), _("Could not read the file:\n{0}").format(e))
            return

        if not raw_rows:
            QMessageBox.information(self, _("Import"), _("The file does not contain any translations."))
            return

        valid_rows, skipped = self._normalize_imported_rows(
            raw_rows, source_language, target_language
        )
        pre_merge_count = len(valid_rows)
        valid_rows = translation_import.merge_rows_by_target(valid_rows)
        merged_in_file_count = pre_merge_count - len(valid_rows)
        if not valid_rows:
            msg = _("The file did not contain any usable translations.")
            if skipped:
                msg += "\n\n" + _(
                    "Rows skipped (missing source or translated text): {0}"
                ).format(len(skipped))
            else:
                msg += "\n\n" + _("Each row needs a source text and a translated text.")
            QMessageBox.warning(self, _("Import"), msg)
            return

        confirm_lines = [
            _("Translations to import into {0}: {1}").format(pair_label, len(valid_rows))
        ]
        if merged_in_file_count:
            confirm_lines.append(_(
                "Duplicate targets merged by combining their source definitions: {0}"
            ).format(merged_in_file_count))
        if skipped:
            confirm_lines.append(_(
                "Rows to be skipped (missing source or translated text): {0}"
            ).format(len(skipped)))
        confirm_lines.append(_("Continue with the import?"))
        reply = QMessageBox.question(
            self,
            _("Confirm Import"),
            "\n\n".join(confirm_lines),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes
        )
        if reply != QMessageBox.Yes:
            return

        try:
            existing = self.data_manager.get_language_pair(source_language, target_language) or []
        except Exception as e:
            logger.exception(_("Could not load the translations to import into: {0}").format(e))
            QMessageBox.warning(
                self,
                _("Import Failed"),
                _("Could not load existing translations:\n{0}").format(e)
            )
            return

        for row in existing:
            translation_import.normalize_target_article_fields(row, target_language)

        existing_by_target = translation_import.index_existing_by_target(existing)
        existing_bare_nouns = translation_import.index_bare_noun_fallback(existing, target_language)
        existing_keys = {
            TranslationsWindow._import_duplicate_key(
                e.get('source_text'), e.get('translated_text'), e.get('target_article'))
            for e in existing
        }
        unique_new = []
        duplicate_count = 0
        merged_into_existing_count = 0
        for t in valid_rows:
            key = TranslationsWindow._import_duplicate_key(
                t['source_text'], t['translated_text'], t.get('target_article'))
            if key in existing_keys:
                duplicate_count += 1
                continue

            target_key = translation_import.target_identity_key(
                t['translated_text'], t.get('target_article', ''))
            existing_row = existing_by_target.get(target_key)
            if existing_row is None and t.get('target_article'):
                # Same word, article learned since the existing row was saved
                # (e.g. imported before target_article existed) -- fold it in
                # rather than creating a second, now-redundant row for it.
                existing_row = existing_bare_nouns.get(t['translated_text'].casefold())
                if existing_row is not None:
                    existing_row['target_article'] = t['target_article']
            if existing_row is not None:
                merged_source = translation_import.merge_source_texts(
                    existing_row.get('source_text', ''), t['source_text'])
                if merged_source != self._coerce_str(existing_row.get('source_text')):
                    existing_row['source_text'] = merged_source
                    existing_keys.add(
                        TranslationsWindow._import_duplicate_key(
                            merged_source, t['translated_text'], t.get('target_article')))
                    merged_into_existing_count += 1
                else:
                    duplicate_count += 1
                continue

            existing_keys.add(key)
            existing_by_target[target_key] = t
            unique_new.append(t)

        imported_count = 0
        save_failed = False
        if unique_new or merged_into_existing_count:
            combined = existing + unique_new
            if self.data_manager.save_language_pair(
                combined, source_language, target_language, force=True
            ):
                imported_count = len(unique_new)
            else:
                save_failed = True

        # Refresh the current view to surface the newly imported rows.
        self.load_translations()
        self.current_page = 0
        self.update_table()

        result_lines = [
            _("Translations imported into {0}: {1}").format(pair_label, imported_count)
        ]
        if merged_in_file_count:
            result_lines.append(_(
                "Duplicate targets merged within the import file: {0}"
            ).format(merged_in_file_count))
        if merged_into_existing_count:
            result_lines.append(_(
                "Entries merged into existing translations with the same target: {0}"
            ).format(merged_into_existing_count))
        if duplicate_count:
            result_lines.append(_(
                "Duplicates skipped (already in your translations): {0}"
            ).format(duplicate_count))
        if skipped:
            result_lines.append(_(
                "Rows skipped (missing source or translated text): {0}"
            ).format(len(skipped)))
        if save_failed:
            result_lines.append(_("The save did not complete; no changes were written."))
        if save_failed:
            logger.error(_("The imported translations could not be saved"))
        else:
            logger.info(_("Translations imported from {0}: {1} (merged: {2}, duplicates: {3}, skipped: {4})").format(
                file_path, imported_count, merged_into_existing_count, duplicate_count, len(skipped)))
        QMessageBox.information(self, _("Import Complete"), "\n".join(result_lines))

    # One ``target - source`` entry per line; no delimiter to interpret, so a
    # comma in a gloss list stays part of the gloss.
    _LINE_IMPORT_EXTENSIONS = ('.txt', '.md')
    _DELIMITED_IMPORT_EXTENSIONS = ('.csv', '.tsv')

    def _parse_import_file(self, file_path):
        """Parse a delimited or line-based import file into a list of row dicts.

        Line-based and headerless files use one ``target - source`` entry per
        line (target on the left, source glosses on the right).

        Raises:
            ValueError: if the file extension is unsupported
            OSError, csv.Error: on read/parse failure
        """
        ext = os.path.splitext(file_path)[1].lower()

        if ext not in self._LINE_IMPORT_EXTENSIONS + self._DELIMITED_IMPORT_EXTENSIONS:
            raise ValueError(_("Unsupported file extension: {0}").format(ext))

        with open(file_path, 'r', encoding='utf-8-sig', newline='') as f:
            content = f.read()

        if not content.strip():
            return []

        if ext in self._LINE_IMPORT_EXTENSIONS:
            return translation_import.lines_to_row_dicts(content.splitlines())

        delimiter = '\t' if ext == '.tsv' else ','
        reader = csv.DictReader(content.splitlines(), delimiter=delimiter)
        rows = [self._normalize_row_keys(row) for row in reader]
        if translation_import.rows_have_translation_fields(rows, self._row_is_blank):
            return rows

        return translation_import.lines_to_row_dicts(content.splitlines())

    @classmethod
    def _normalize_row_keys(cls, row):
        """Map flexible header/key names to canonical fields, preserving extras."""
        if not isinstance(row, dict):
            return {}
        normalized = {}
        for raw_key, value in row.items():
            if raw_key is None:
                continue
            key = str(raw_key).strip().lower().replace(' ', '_').replace('-', '_')
            mapped = None
            for canonical, group in cls._IMPORT_FIELD_ALIASES.items():
                if key in group:
                    mapped = canonical
                    break
            normalized[mapped or key] = value
        return normalized

    @staticmethod
    def _coerce_str(value):
        if value is None:
            return ''
        if isinstance(value, str):
            return value.strip()
        return str(value).strip()

    @classmethod
    def _row_is_blank(cls, row):
        """True when a parsed row has no non-empty values (e.g. trailing empty CSV line)."""
        if not isinstance(row, dict):
            return True
        for value in row.values():
            if isinstance(value, list):
                # csv.DictReader puts extra trailing-comma fields in a list under None
                if any(cls._coerce_str(v) for v in value):
                    return False
            elif cls._coerce_str(value):
                return False
        return True

    @staticmethod
    def _import_duplicate_key(source_text, translated_text, target_article=''):
        """Trimmed, case-insensitive key for import deduplication only."""
        return (
            TranslationsWindow._coerce_str(source_text).casefold(),
            TranslationsWindow._coerce_str(target_article).casefold(),
            TranslationsWindow._coerce_str(translated_text).casefold(),
        )

    @staticmethod
    def _primary_language_tag(language_code):
        """BCP 47 primary language subtag (e.g. en-US → en), lowercased."""
        if not language_code:
            return ''
        return str(language_code).strip().lower().replace('_', '-').split('-')[0]

    # Languages where uppercasing only the first character still matches typical
    # imported phrase/sentence conventions. German (mandatory noun caps), Romance
    # languages (lighter capitalization than English in titles and headings),
    # Latin (often lowercase in sources), Turkic locales with dotted-I rules,
    # and unknown codes default to preserving file casing.
    _AUTO_CAPITALIZE_PRIMARY_TAGS = frozenset({
        'en',
        'nl', 'af',
        'sv', 'no', 'nb', 'nn', 'da', 'is', 'fo',
        'fi',
        'pl', 'cs', 'sk', 'hr', 'sl',
        'bg', 'sr', 'mk', 'ru', 'uk', 'be',
        'el',
        'et', 'lv', 'lt',
        'hu', 'ro',
        'sq',
        'ga', 'cy',
        'mt',
    })

    @classmethod
    def _capitalize_first(cls, text, language_code):
        """Uppercase the first character only when the language allowlists it."""
        if not text:
            return text
        primary = cls._primary_language_tag(language_code)
        if primary not in cls._AUTO_CAPITALIZE_PRIMARY_TAGS:
            return text
        return text[0].upper() + text[1:]

    def _normalize_imported_rows(self, rows, source_language, target_language):
        """Validate rows and stamp the active pair onto each one.

        Returns:
            tuple[list[dict], list]: (valid_rows, skipped_rows)
        """
        valid = []
        skipped = []

        for raw in rows:
            if not isinstance(raw, dict):
                skipped.append(raw)
                continue

            # Silently drop entirely-empty rows (e.g. trailing blank line in a CSV).
            if self._row_is_blank(raw):
                continue

            source_text = self._coerce_str(raw.get('source_text'))
            translated_text = self._coerce_str(raw.get('translated_text'))

            if not source_text or not translated_text:
                line = translation_import.extract_line_from_row(raw)
                if line:
                    split = translation_import.split_translation_line(line)
                    if split:
                        translated_text, source_text = split

            if not source_text or not translated_text:
                skipped.append(raw)
                continue

            source_text = self._capitalize_first(source_text, source_language)
            translated_text = self._capitalize_first(translated_text, target_language)

            # Protect commas that are a pause within one phrase (e.g. "are, in
            # fact, those") rather than a separator between independent
            # glosses, before merge_rows_by_target()/merge_source_texts() or
            # any other split(',') consumer ever sees this row.
            source_text = translation_import.protect_prose_commas(source_text)

            target_article, translated_text = translation_import.extract_target_article(
                translated_text, target_language)

            date_added = self._coerce_str(raw.get('date_added'))
            if not date_added:
                date_added = datetime.now().strftime(TranslationDataManager.DATE_ADDED_FORMAT)

            row = {
                'source_text': source_text,
                'translated_text': translated_text,
                'source_language': source_language,
                'target_language': target_language,
                'notes': self._coerce_str(raw.get('notes')),
                'date_added': date_added,
            }
            if target_article:
                row['target_article'] = target_article
            valid.append(row)

        return valid, skipped
