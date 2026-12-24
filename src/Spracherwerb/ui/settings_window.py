"""Editor for the settings in config.json that take effect in the app."""

import threading
from dataclasses import dataclass
from typing import Any, Callable, Optional

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
    QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QScrollArea,
    QSpinBox, QStackedWidget, QTabWidget, QVBoxLayout, QWidget,
)

from extensions.llm import LLMClient, LLMResponseException, LLMSettings, usage
from extensions.llm.settings import (
    BACKEND_ANTHROPIC, BACKEND_OLLAMA, BACKEND_OPENAI_COMPATIBLE, DEFAULT_BASE_URLS, is_remote_url,
)
from lib.multi_display import SmartWindow
from Spracherwerb.ui.app_style import AppStyle
from Spracherwerb.config import config
from Spracherwerb.llm.llm_config import USER_AGENT, llm_settings_from_config
from Spracherwerb.llm.llm_secrets import LLM_API_KEY_ID, get_llm_api_key, set_llm_api_key
from lib.logging_setup import get_logger
from lib.translations import _, mark_for_translation

logger = get_logger(__name__)

# When a changed setting takes effect.
APPLIES_NOW = "now"
APPLIES_NEXT_ACTIVITY = "next_activity"
APPLIES_AFTER_RESTART = "restart"

PATH_DIRECTORY = "directory"
PATH_FILE = "file"

# (provider value in config, product name)
TTS_PROVIDERS = [
    ("coqui", "Coqui"),
    ("kokoro", "Kokoro"),
    ("piper", "Piper"),
    ("f5tts", "F5-TTS"),
    ("maskgct", "MaskGCT"),
    ("zonos", "Zonos"),
]

PIPER_QUALITIES = [
    (mark_for_translation("Medium"), "medium"),
    (mark_for_translation("High"), "high"),
    (mark_for_translation("Low"), "low"),
    (mark_for_translation("Very low"), "x_low"),
]

_MAX_INT = 1_000_000_000


# The tabs scroll, and the wheel over one of these would change its value.
class _ComboBox(QComboBox):
    def wheelEvent(self, event):
        event.ignore()


class _SpinBox(QSpinBox):
    def wheelEvent(self, event):
        event.ignore()


class _DoubleSpinBox(QDoubleSpinBox):
    def wheelEvent(self, event):
        event.ignore()


class _ResultBridge(QObject):
    """Carries a worker thread's result to the GUI thread."""

    posted = Signal(object)


@dataclass
class _Field:
    """One setting. *key* is the config key, or "parent.child" for a value in
    a nested object. *saved* is what *read* returned when last in step with
    the config, so only values the user changed are written."""

    key: str
    label: str
    read: Callable[[], Any]
    saved: Any
    applies: str = APPLIES_NOW
    check: Optional[Callable[[Any], Optional[str]]] = None

    @property
    def is_changed(self) -> bool:
        return self.read() != self.saved


class SettingsWindow(SmartWindow):
    # Emitted after saving a setting that a running session does not pick up.
    session_settings_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(persistent_parent=parent, title=_("Settings"), geometry="760x680")
        self.setMinimumSize(600, 450)
        self.setStyleSheet(AppStyle.get_global_stylesheet())
        self.setPalette(AppStyle.apply_theme_to_palette(self.palette()))

        self.fields = {}
        self.widgets = {}

        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)
        self._build_general_tab(self._add_tab(_("General")))
        self._build_llm_tab(self._add_tab(_("Language Model")))
        self._build_speech_tab(self._add_tab(_("Speech")))
        self._build_services_tab(self._add_tab(_("Services")))

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        buttons = QHBoxLayout()
        buttons.addStretch()
        self.save_button = QPushButton(_("Save"))
        self.save_button.clicked.connect(lambda: self.save())
        buttons.addWidget(self.save_button)
        self.close_button = QPushButton(_("Close"))
        self.close_button.clicked.connect(self.close)
        buttons.addWidget(self.close_button)
        layout.addLayout(buttons)

    # -- Building blocks ----------------------------------------------------

    def _add_tab(self, title) -> QVBoxLayout:
        content = QWidget()
        layout = QVBoxLayout(content)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)
        self.tabs.addTab(scroll, title)
        return layout

    @staticmethod
    def _add_group(outer, title) -> QFormLayout:
        group = QGroupBox(title)
        form = QFormLayout(group)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        outer.addWidget(group)
        return form

    @staticmethod
    def _config_value(key):
        parent, _dot, child = key.partition(".")
        value = getattr(config, parent, None)
        return (value or {}).get(child) if child else value

    def _register(self, key, label, widget, read, applies, check=None):
        self.widgets[key] = widget
        self.fields[key] = _Field(key, label, read, read(), applies, check)

    def _add_text(self, form, key, label, applies=APPLIES_NOW, placeholder="",
                  password=False, blank=""):
        """*blank* is the value stored for an empty field."""
        entry = QLineEdit()
        entry.setText(str(self._config_value(key) or ""))
        entry.setPlaceholderText(placeholder)
        if password:
            entry.setEchoMode(QLineEdit.Password)
        form.addRow(label, entry)
        self._register(key, label, entry, lambda: entry.text().strip() or blank, applies)
        return entry

    def _add_checkbox(self, form, key, label, applies=APPLIES_NOW):
        checkbox = QCheckBox(label)
        checkbox.setChecked(bool(self._config_value(key)))
        form.addRow(checkbox)
        self._register(key, label, checkbox, checkbox.isChecked, applies)
        return checkbox

    def _add_int(self, form, key, label, minimum, applies=APPLIES_NOW, maximum=_MAX_INT):
        spin = _SpinBox()
        spin.setRange(minimum, maximum)
        spin.setValue(int(self._config_value(key) or 0))
        form.addRow(label, spin)
        self._register(key, label, spin, spin.value, applies)
        return spin

    def _add_choice(self, form, key, label, choices, applies=APPLIES_NOW):
        """*choices* are (display text, value) pairs. A configured value that
        is not among them is offered as it is, so opening the window does not
        change it."""
        combo = _ComboBox()
        for text, value in choices:
            combo.addItem(text, value)
        current = self._config_value(key)
        if combo.findData(current) < 0:
            combo.addItem(str(current), current)
        combo.setCurrentIndex(combo.findData(current))
        form.addRow(label, combo)
        self._register(key, label, combo, combo.currentData, applies)
        return combo

    def _add_color(self, form, key, label):
        entry = QLineEdit(str(self._config_value(key) or ""))
        button = QPushButton(_("Choose..."))

        def choose():
            color = QColorDialog.getColor(QColor(entry.text().strip()), self, label)
            if color.isValid():
                entry.setText(color.name())

        button.clicked.connect(lambda: choose())
        form.addRow(label, self._in_row(entry, button))

        def check(value):
            return None if QColor(value).isValid() else _("{0} is not a color.").format(value or '""')

        self._register(key, label, entry, lambda: entry.text().strip(), APPLIES_AFTER_RESTART, check)

    def _add_path(self, form, key, label, kind, applies=APPLIES_NOW, file_filter=""):
        """Shows the path as written in the file, which may hold {HOME} or
        name something that does not exist."""
        stored = config.dict.get(key)
        entry = QLineEdit(str((getattr(config, key, None) if stored is None else stored) or ""))
        button = QPushButton(_("Browse..."))

        def browse():
            start = str(getattr(config, key, None) or "")
            if kind == PATH_DIRECTORY:
                path = QFileDialog.getExistingDirectory(self, label, start)
            else:
                path, _filter = QFileDialog.getOpenFileName(self, label, start, file_filter)
            if path:
                entry.setText(path)

        button.clicked.connect(lambda: browse())
        form.addRow(label, self._in_row(entry, button))

        def check(value):
            try:
                if kind == PATH_DIRECTORY:
                    config.validate_and_set_directory(value, override=True)
                else:
                    config.validate_and_set_filepath(value, override=True)
            except Exception:
                return _("{0} does not exist.").format(value)
            return None

        self._register(key, label, entry, lambda: entry.text().strip(), applies, check)

    @staticmethod
    def _in_row(entry, button) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(entry)
        layout.addWidget(button)
        return row

    # -- Tabs ---------------------------------------------------------------

    def _build_general_tab(self, outer):
        lessons = self._add_group(outer, _("Lessons"))
        self._add_int(lessons, "learning_config.max_new_words_per_session",
                      _("Words per vocabulary session:"), 1, maximum=1000)
        self._add_checkbox(lessons, "enable_visual_learning",
                           _("Use generated images"), APPLIES_NEXT_ACTIVITY)

        appearance = self._add_group(outer, _("Appearance"))
        self._add_checkbox(appearance, "enable_dark_mode",
                           _("Dark theme (uses the colors below)"), APPLIES_AFTER_RESTART)
        self._add_color(appearance, "background_color", _("Background color:"))
        self._add_color(appearance, "foreground_color", _("Text color:"))

        files = self._add_group(outer, _("Files"))
        self._add_path(files, "backup_dir", _("Backup folder for translations:"), PATH_DIRECTORY)

        advanced = self._add_group(outer, _("Advanced"))
        self._add_checkbox(advanced, "auto_fix_vlc_plugin_cache",
                           _("Repair an outdated VLC plugin cache at startup"), APPLIES_AFTER_RESTART)
        self._add_checkbox(advanced, "debug", _("Log messages sent to the image generator"))
        outer.addStretch()

    def _build_llm_tab(self, outer):
        server = self._add_group(outer, _("Server"))
        self._llm_backend_combo = self._add_choice(server, "llm_backend", _("Kind of server:"), [
            ("Ollama", BACKEND_OLLAMA),
            (_("OpenAI-compatible (Basalt, llama.cpp, LM Studio, vLLM, hosted APIs)"),
             BACKEND_OPENAI_COMPATIBLE),
            ("Anthropic", BACKEND_ANTHROPIC),
        ])
        self._llm_url_entry = self._add_text(server, "llm_base_url", _("Address (blank for the default):"))
        self._llm_backend_combo.currentIndexChanged.connect(
            lambda _index: self._update_llm_url_placeholder())
        self._update_llm_url_placeholder()

        # Not among the fields: the key goes to encrypted storage, not the file.
        self._llm_api_key_entry = QLineEdit()
        self._llm_api_key_entry.setEchoMode(QLineEdit.Password)
        self._saved_llm_api_key = get_llm_api_key()
        self._llm_api_key_entry.setText(self._saved_llm_api_key)
        server.addRow(_("API key (local servers need none):"), self._llm_api_key_entry)

        self._llm_model_combo = _ComboBox()
        self._llm_model_combo.setEditable(True)
        self._llm_model_combo.setInsertPolicy(QComboBox.NoInsert)
        self._llm_model_combo.setEditText(config.llm_model_name or "")
        label = _("Model (blank for the first the server lists):")
        server.addRow(label, self._llm_model_combo)
        self._register("llm_model_name", label, self._llm_model_combo,
                       lambda: self._llm_model_combo.currentText().strip(), APPLIES_NOW)

        self._llm_test_button = QPushButton(_("Test Connection"))
        self._llm_test_button.clicked.connect(lambda: self._test_llm_connection())
        self._llm_test_label = QLabel("")
        self._llm_test_label.setWordWrap(True)
        server.addRow(self._llm_test_button, self._llm_test_label)
        self._llm_test_bridge = _ResultBridge(self)
        self._llm_test_bridge.posted.connect(self._show_llm_test_result)

        limits = self._add_group(outer, _("Limits"))
        timeout = _DoubleSpinBox()
        timeout.setRange(1, 86_400)
        timeout.setDecimals(0)
        timeout.setValue(config.llm_timeout_seconds)
        timeout.setToolTip(_("Models that reason before answering get at least 300 seconds."))
        label = _("Longest wait for a response (seconds):")
        limits.addRow(label, timeout)
        self._register("llm_timeout_seconds", label, timeout, timeout.value, APPLIES_NOW)
        self._add_int(limits, "llm_daily_request_limit",
                      _("Requests per day to another machine (0 for no limit):"), 0)
        self._llm_usage_label = QLabel(self._llm_usage_text())
        limits.addRow(_("Requests to the saved server:"), self._llm_usage_label)
        self._add_int(limits, "llm_max_concurrent_requests", _("Requests sent at once:"), 1, maximum=100)

        output = self._add_group(outer, _("Output"))
        self._add_checkbox(output, "llm_use_streaming", _("Receive responses piece by piece"))
        self._add_checkbox(output, "llm_stream_redundancy",
                           _("Stop repetitive output and apply the reasoning limit"))
        budget = self._add_int(output, "llm_thinking_budget_chars", _("Reasoning limit (characters):"), 0)
        # The lowest value stands for a setting that is not in the file.
        budget.setSpecialValueText(_("Default"))
        self.fields["llm_thinking_budget_chars"].read = lambda: budget.value() or None
        self.fields["llm_thinking_budget_chars"].saved = budget.value() or None
        self._add_checkbox(output, "llm_track_prompts_and_responses",
                           _("Keep a file with prompts and responses, including your answers"))

        ollama = self._add_group(outer, _("Ollama Only"))
        self._add_int(ollama, "llm_context_length",
                      _("Context size in tokens (0 for the model's default):"), 0)
        self._add_text(ollama, "llm_keep_alive", _("Keep the model loaded:"),
                       placeholder=_("e.g. 10m, or -1 for always"))
        outer.addStretch()

    def _build_speech_tab(self, outer):
        general = self._add_group(outer, _("Speech Output"))
        self._add_checkbox(general, "enable_pronunciation_practice",
                           _("Speak lesson texts"), APPLIES_NEXT_ACTIVITY)
        self._add_checkbox(general, "disable_tts",
                           _("Turn off speech synthesis entirely"), APPLIES_NEXT_ACTIVITY)
        self._add_int(general, "max_chunk_tokens",
                      _("Longest text spoken in one piece (tokens):"), 10, APPLIES_AFTER_RESTART, 10_000)
        self._tts_provider_combo = self._add_choice(
            general, "tts_provider", _("Speech engine:"),
            [(name, value) for value, name in TTS_PROVIDERS], APPLIES_NEXT_ACTIVITY)

        # One page per entry of TTS_PROVIDERS, in the same order.
        self._tts_pages = QStackedWidget()
        for value, name in TTS_PROVIDERS:
            page = QWidget()
            page_layout = QVBoxLayout(page)
            page_layout.setContentsMargins(0, 0, 0, 0)
            getattr(self, f"_build_{value}_group")(self._add_group(page_layout, name))
            page_layout.addStretch()
            self._tts_pages.addWidget(page)
        outer.addWidget(self._tts_pages)
        self._tts_provider_combo.currentIndexChanged.connect(lambda _index: self._show_tts_page())
        self._show_tts_page()
        outer.addStretch()

    def _show_tts_page(self):
        values = [value for value, _name in TTS_PROVIDERS]
        current = self._tts_provider_combo.currentData()
        if current in values:
            self._tts_pages.setCurrentIndex(values.index(current))
        self._tts_pages.setVisible(current in values)

    def _build_coqui_group(self, form):
        self._add_path(form, "coqui_tts_location", _("Coqui TTS source folder:"),
                       PATH_DIRECTORY, APPLIES_NEXT_ACTIVITY)

    def _build_kokoro_group(self, form):
        self._add_text(form, "kokoro_voice", _("Voice:"), APPLIES_NEXT_ACTIVITY)
        self._add_text(form, "kokoro_model", _("Model:"), APPLIES_NEXT_ACTIVITY)

    def _build_piper_group(self, form):
        self._add_path(form, "piper_model_path", _("Voice model (blank to choose by language):"),
                       PATH_FILE, APPLIES_NEXT_ACTIVITY, _("Piper voices (*.onnx)"))
        self._add_choice(form, "piper_quality", _("Quality of chosen voices:"),
                         [(_(label), value) for label, value in PIPER_QUALITIES], APPLIES_NEXT_ACTIVITY)
        self._add_checkbox(form, "piper_auto_download",
                           _("Download missing voices"), APPLIES_NEXT_ACTIVITY)
        self._add_path(form, "piper_voices_dir", _("Folder for voices (blank for the default):"),
                       PATH_DIRECTORY, APPLIES_NEXT_ACTIVITY)

    def _build_f5tts_group(self, form):
        self._add_reference_audio(form, "f5tts_reference_audio")
        self._add_text(form, "f5tts_reference_text", _("Text spoken in the recording:"),
                       APPLIES_NEXT_ACTIVITY)
        self._add_text(form, "f5tts_model", _("Model:"), APPLIES_NEXT_ACTIVITY)

    def _build_maskgct_group(self, form):
        self._add_reference_audio(form, "maskgct_reference_audio")
        self._add_text(form, "maskgct_language", _("Language code to speak:"), APPLIES_NEXT_ACTIVITY)

    def _build_zonos_group(self, form):
        self._add_reference_audio(form, "zonos_reference_audio")
        self._add_text(form, "zonos_language", _("Language code to speak:"), APPLIES_NEXT_ACTIVITY)
        self._add_text(form, "zonos_model", _("Model:"), APPLIES_NEXT_ACTIVITY)

    def _add_reference_audio(self, form, key):
        self._add_path(form, key, _("Recording of the voice to imitate:"), PATH_FILE,
                       APPLIES_NEXT_ACTIVITY, _("Audio files (*.wav *.mp3 *.flac *.ogg)"))

    def _build_services_tab(self, outer):
        images = self._add_group(outer, _("Image Generation (Teikr)"))
        self._add_text(images, "server_host", _("Host:"), APPLIES_NEXT_ACTIVITY)
        self._add_int(images, "server_port", _("Port:"), 1, APPLIES_NEXT_ACTIVITY, 65_535)
        self._add_text(images, "server_password", _("Password:"), APPLIES_NEXT_ACTIVITY, password=True)
        self._add_text(images, "teikr_client_id", _("Name shown in Teikr (blank for the default):"),
                       APPLIES_NEXT_ACTIVITY, blank=None)

        corrections = self._add_group(outer, _("Writing Corrections (LanguageTool)"))
        self._add_text(corrections, "api_keys.languagetool", _("API key (blank for the free service):"),
                       APPLIES_NEXT_ACTIVITY, password=True, blank=None)
        outer.addStretch()

    # -- LLM server ---------------------------------------------------------

    def _update_llm_url_placeholder(self):
        self._llm_url_entry.setPlaceholderText(
            DEFAULT_BASE_URLS.get(self._llm_backend_combo.currentData(), ""))

    @staticmethod
    def _llm_server_url():
        """Address of the saved server."""
        return ((config.llm_base_url or "").strip()
                or DEFAULT_BASE_URLS.get(config.llm_backend, "")).rstrip("/")

    @staticmethod
    def _llm_usage_text():
        try:
            session, today = usage.counts(llm_settings_from_config())
        except LLMResponseException:
            return _("(unknown)")
        return _("{0} this session, {1} today").format(session, today)

    def _test_llm_connection(self):
        """Check the server in the fields, saved or not, on a worker thread."""
        try:
            settings = LLMSettings(
                backend=self._llm_backend_combo.currentData(),
                base_url=self._llm_url_entry.text().strip() or None,
                api_key=self._llm_api_key_entry.text().strip(),
                state_key="settings_test",
                user_agent=USER_AGENT,
            )
        except ValueError as e:
            self._llm_test_label.setText(_("Test failed: {0}").format(e))
            return
        self._llm_test_button.setEnabled(False)
        self._llm_test_label.setText(_("Testing {0} ...").format(settings.resolved_base_url))
        # The thread holds the bridge only: dropping the last reference to the
        # window there would destroy a widget outside the GUI thread.
        bridge = self._llm_test_bridge

        def work():
            result = {}
            try:
                client = LLMClient(settings)
                result["health"] = client.health(use_cache=False)
                if result["health"].reachable:
                    try:
                        result["models"] = client.list_models()
                    except LLMResponseException as e:
                        result["models_error"] = str(e)
            except Exception as e:
                result["error"] = str(e)
            try:
                bridge.posted.emit(result)
            except RuntimeError:
                pass  # The window is gone.

        threading.Thread(target=work, name="llm-settings-test", daemon=True).start()

    def _show_llm_test_result(self, result):
        self._llm_test_button.setEnabled(True)
        if "error" in result:
            self._llm_test_label.setText(_("Test failed: {0}").format(result["error"]))
            return
        health = result["health"]
        if not health.reachable:
            self._llm_test_label.setText(_("Not reachable: {0}").format(health.detail))
            return
        if "models_error" in result:
            self._llm_test_label.setText(
                _("Reachable, but its models could not be listed: {0}").format(result["models_error"]))
            return
        models = result["models"]
        self._llm_test_label.setText(
            _("Reachable. Models: {0}").format(", ".join(models) if models else _("(none listed)")))
        current = self._llm_model_combo.currentText()
        self._llm_model_combo.clear()
        self._llm_model_combo.addItems(models)
        self._llm_model_combo.setEditText(current)

    def _remote_llm_messages(self, previous_url):
        """What to tell the user about a saved server on another machine: what
        it receives if it is a new one, and that it needs a model name."""
        url = self._llm_server_url()
        if not is_remote_url(url):
            return []
        messages = []
        if url != previous_url:
            messages.append(_(
                "The language model server {0} is not on this computer. Lesson prompts and your "
                "answers will be sent to it, and hosted APIs can charge for each request."
            ).format(url))
        if not config.llm_model_name:
            messages.append(_(
                "Enter a model name: hosted APIs do not always list their models, and the first "
                "one listed may be expensive."))
        return messages

    # -- Saving -------------------------------------------------------------

    def _llm_api_key_changed(self) -> bool:
        return self._llm_api_key_entry.text().strip() != self._saved_llm_api_key

    def has_changes(self) -> bool:
        return self._llm_api_key_changed() or any(f.is_changed for f in self.fields.values())

    def _problems(self, changed):
        """One line per changed field with an invalid value."""
        problems = []
        for field in changed:
            problem = field.check(field.read()) if field.check else None
            if problem:
                problems.append(f"{field.label} {problem}")
        return problems

    @staticmethod
    def _values_to_save(changed):
        """Config values by top-level key; nested objects are written whole."""
        values = {}
        for field in changed:
            parent, _dot, child = field.key.partition(".")
            if child:
                if parent not in values:
                    values[parent] = {**(config.dict.get(parent) or {}), **getattr(config, parent)}
                values[parent][child] = field.read()
            else:
                values[parent] = field.read()
        return values

    def save(self) -> bool:
        """Write the changed settings. False if nothing or not all could be saved."""
        changed = [f for f in self.fields.values() if f.is_changed]
        problems = self._problems(changed)
        if problems:
            QMessageBox.warning(self, _("Settings Not Saved"), "\n".join(problems))
            return False

        previous_url = self._llm_server_url()
        if changed:
            values = self._values_to_save(changed)
            if not config.save_values(values):
                QMessageBox.critical(
                    self, _("Settings Not Saved"),
                    _("The settings could not be written to {0}. See the log for details.").format(
                        config.config_path))
                return False
            # Names only: a value can be a password.
            logger.info(_("Settings saved: {0}").format(", ".join(values)))
            for field in changed:
                field.saved = field.read()

        key_saved = self._save_llm_api_key()
        self._llm_usage_label.setText(self._llm_usage_text())
        applies = {f.applies for f in changed}
        self._show_saved_status(applies)
        if APPLIES_NEXT_ACTIVITY in applies:
            self.session_settings_changed.emit()
        messages = self._remote_llm_messages(previous_url)
        if messages:
            QMessageBox.warning(self, _("Server on Another Machine"), "\n\n".join(messages))
        return key_saved

    def _show_saved_status(self, applies):
        lines = [_("Settings saved.")]
        if APPLIES_NEXT_ACTIVITY in applies:
            lines.append(_("Some changes apply once you switch to another learning mode."))
        if APPLIES_AFTER_RESTART in applies:
            lines.append(_("Some changes apply after a restart."))
        self.status_label.setText(" ".join(lines))

    def _save_llm_api_key(self) -> bool:
        if not self._llm_api_key_changed():
            return True
        api_key = self._llm_api_key_entry.text().strip()
        if not set_llm_api_key(api_key):
            QMessageBox.critical(
                self, _("API Key Not Saved"),
                _("The API key could not be written to encrypted storage. See the log for details."))
            return False
        self._saved_llm_api_key = api_key
        # A key left in the file would take precedence over the stored one.
        if config.llm_api_key:
            config.save_values({LLM_API_KEY_ID: ""})
        return True

    def closeEvent(self, event):
        if self.has_changes():
            answer = QMessageBox.question(
                self, _("Unsaved Changes"), _("Save the changed settings?"),
                QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
            if answer == QMessageBox.Cancel or (answer == QMessageBox.Save and not self.save()):
                event.ignore()
                return
        event.accept()
