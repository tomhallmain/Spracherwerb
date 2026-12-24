"""SettingsWindow against the per-test config file. No server is contacted."""

import json
import time
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QApplication, QLineEdit, QMessageBox

import Spracherwerb.ui.settings_window as settings_module
from extensions.llm import HealthStatus, LLMResponseException
from Spracherwerb.ui.settings_window import TTS_PROVIDERS, SettingsWindow
from Spracherwerb.config import Config, config
from lib.translations import _

_REMOTE = "https://api.example.com/v1"


def stored():
    with open(config.config_path, encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture
def boxes(monkeypatch):
    """Titles of the message boxes shown; *answer* is what questions return."""
    shown = SimpleNamespace(titles=[], texts=[], answer=QMessageBox.Discard)

    def show(_parent, title, text, *_args):
        shown.titles.append(title)
        shown.texts.append(text)
        return shown.answer

    for name in ("warning", "critical", "question", "information"):
        monkeypatch.setattr(settings_module.QMessageBox, name, show)
    return shown


@pytest.fixture
def keys(monkeypatch):
    """The values given to set_llm_api_key; the store starts out empty."""
    saved = []
    monkeypatch.setattr(settings_module, "get_llm_api_key", lambda: "")
    monkeypatch.setattr(settings_module, "set_llm_api_key", lambda value: saved.append(value) or True)
    return saved


@pytest.fixture
def window(qapp, boxes, keys):
    widget = SettingsWindow()
    yield widget
    widget.deleteLater()


def choose(combo, value):
    combo.setCurrentIndex(combo.findData(value))


class TestSaving:
    def test_opening_changes_nothing(self, window):
        assert not window.has_changes()

    def test_saving_without_changes_leaves_the_file_alone(self, window):
        before = stored()
        assert window.save()
        assert stored() == before

    def test_only_changed_keys_are_written(self, window):
        before = stored()
        window.widgets["llm_timeout_seconds"].setValue(240)
        window.widgets["debug"].setChecked(True)
        assert window.save()
        assert stored() == {**before, "llm_timeout_seconds": 240.0, "debug": True}
        assert config.llm_timeout_seconds == 240.0 and config.debug is True
        assert not window.has_changes()

    def test_saved_values_load_again(self, window):
        window.widgets["kokoro_voice"].setText("af_bella")
        choose(window.widgets["tts_provider"], "kokoro")
        window.widgets["learning_config.max_new_words_per_session"].setValue(7)
        assert window.save()
        loaded = Config(config_path=config.config_path)
        assert (loaded.kokoro_voice, loaded.tts_provider) == ("af_bella", "kokoro")
        assert loaded.learning_config["max_new_words_per_session"] == 7

    def test_nested_values_keep_their_siblings(self, window):
        before = stored()["api_keys"]
        window.widgets["api_keys.languagetool"].setText("lt-key")
        assert window.save()
        assert stored()["api_keys"] == {**before, "languagetool": "lt-key"}
        assert config.api_keys["languagetool"] == "lt-key"

    def test_default_reasoning_limit_is_stored_as_null(self, window):
        window.widgets["llm_thinking_budget_chars"].setValue(0)
        assert window.save()
        assert stored()["llm_thinking_budget_chars"] is None

    def test_failed_write_is_reported_and_can_be_retried(self, window, boxes, monkeypatch):
        window.widgets["debug"].setChecked(True)
        with monkeypatch.context() as patch:
            patch.setattr(config, "save_values", lambda _values: False)
            assert not window.save()
        assert boxes.titles == [_("Settings Not Saved")]
        assert window.has_changes()
        assert window.save()
        assert stored()["debug"] is True

    @pytest.mark.parametrize("key, value", [
        ("background_color", "no-such-color"),
        ("background_color", ""),
        ("backup_dir", "/no/such/folder"),
        ("piper_model_path", "/no/such/voice.onnx"),
    ])
    def test_invalid_value_stops_the_save(self, window, boxes, key, value):
        before = stored()
        window.widgets["debug"].setChecked(True)
        window.widgets[key].setText(value)
        assert not window.save()
        assert boxes.titles == [_("Settings Not Saved")]
        assert stored() == before

    def test_path_is_stored_as_entered_and_used(self, window, tmp_path):
        target = tmp_path / "elsewhere"
        target.mkdir()
        window.widgets["backup_dir"].setText(str(target))
        assert window.save()
        assert stored()["backup_dir"] == str(target)
        assert config.backup_dir == str(target)


class TestSessionSignal:
    @pytest.mark.parametrize("key, expected", [("disable_tts", 1), ("debug", 0)])
    def test_emitted_for_settings_a_session_holds(self, window, key, expected):
        emitted = []
        window.session_settings_changed.connect(lambda: emitted.append(1))
        window.widgets[key].toggle()
        assert window.save()
        assert len(emitted) == expected


class TestClosing:
    @pytest.mark.parametrize("answer, closes, saved", [
        (QMessageBox.Cancel, False, False),
        (QMessageBox.Discard, True, False),
        (QMessageBox.Save, True, True),
    ])
    def test_unsaved_changes_are_asked_about(self, window, boxes, answer, closes, saved):
        boxes.answer = answer
        window.widgets["debug"].setChecked(True)
        event = QCloseEvent()
        window.closeEvent(event)
        assert event.isAccepted() is closes
        assert stored()["debug"] is saved

    def test_no_question_without_changes(self, window, boxes):
        window.closeEvent(QCloseEvent())
        assert boxes.titles == []


class TestSpeechTab:
    @pytest.mark.parametrize("index, value", [(i, value) for i, (value, _name) in enumerate(TTS_PROVIDERS)])
    def test_page_follows_the_engine(self, window, index, value):
        choose(window.widgets["tts_provider"], value)
        assert window._tts_pages.currentIndex() == index

    def test_unknown_engine_is_kept(self, qapp, boxes, keys, monkeypatch):
        monkeypatch.setattr(config, "tts_provider", "other")
        widget = SettingsWindow()
        try:
            assert widget.widgets["tts_provider"].currentData() == "other"
            assert not widget.has_changes()
        finally:
            widget.deleteLater()


class TestApiKey:
    def test_key_is_masked_and_not_among_the_fields(self, window):
        assert "llm_api_key" not in window.fields
        assert window._llm_api_key_entry.echoMode() == QLineEdit.Password

    def test_only_a_changed_key_is_stored(self, window, keys):
        window.save()
        assert keys == []
        window._llm_api_key_entry.setText(" sk-1 ")
        assert window.save()
        assert window.save()
        assert keys == ["sk-1"]
        assert "sk-1" not in json.dumps(stored())

    def test_failure_to_store_the_key_is_reported(self, window, boxes, monkeypatch):
        monkeypatch.setattr(settings_module, "set_llm_api_key", lambda _value: False)
        window._llm_api_key_entry.setText("sk-1")
        assert not window.save()
        assert boxes.titles == [_("API Key Not Saved")]
        assert window.has_changes()


class TestRemoteServer:
    def test_new_remote_server_is_announced_once(self, window, boxes):
        window.widgets["llm_base_url"].setText(_REMOTE)
        window.widgets["llm_model_name"].setEditText("m")
        window.save()
        window.save()
        assert len(boxes.texts) == 1
        assert _REMOTE in boxes.texts[0]

    def test_missing_model_name_is_reported_each_time(self, window, boxes):
        window.widgets["llm_base_url"].setText(_REMOTE)
        window.save()
        window.save()
        assert len(boxes.texts) == 2


class TestConnectionTest:
    @staticmethod
    def _client(reachable=True, models=(), detail=""):
        def list_models():
            if isinstance(models, Exception):
                raise models
            return list(models)

        return SimpleNamespace(
            health=lambda use_cache: HealthStatus(reachable, reachable, detail), list_models=list_models)

    @staticmethod
    def _run(window, monkeypatch, client):
        monkeypatch.setattr(settings_module, "LLMClient", lambda settings: client)
        window._test_llm_connection()
        deadline = time.monotonic() + 5
        while not window._llm_test_button.isEnabled() and time.monotonic() < deadline:
            QApplication.processEvents()
            time.sleep(0.01)
        assert window._llm_test_button.isEnabled()
        return window._llm_test_label.text()

    def test_models_are_offered_and_the_entered_name_is_kept(self, window, monkeypatch):
        combo = window.widgets["llm_model_name"]
        combo.setEditText("mine")
        assert "a, b" in self._run(window, monkeypatch, self._client(models=["a", "b"]))
        assert [combo.itemText(i) for i in range(combo.count())] == ["a", "b"]
        assert combo.currentText() == "mine"

    def test_unreachable_server(self, window, monkeypatch):
        text = self._run(window, monkeypatch, self._client(reachable=False, detail="refused"))
        assert text == _("Not reachable: {0}").format("refused")

    def test_server_that_lists_no_models(self, window, monkeypatch):
        text = self._run(window, monkeypatch, self._client(models=LLMResponseException("no list")))
        assert "no list" in text

    def test_unexpected_error_enables_the_button_again(self, window, monkeypatch):
        text = self._run(window, monkeypatch, SimpleNamespace())
        assert text.startswith(_("Test failed: {0}").format(""))

    def test_placeholder_follows_the_backend(self, window):
        assert window._llm_url_entry.placeholderText().endswith(":11434")
        choose(window.widgets["llm_backend"], "anthropic")
        assert "anthropic" in window._llm_url_entry.placeholderText()
