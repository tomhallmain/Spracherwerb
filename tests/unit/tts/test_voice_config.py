"""The voice each speech provider is asked for."""

import pytest

from Spracherwerb.learning.voice import Voice
from Spracherwerb.tts.providers import TTSProviderType


def _config_for(provider, monkeypatch):
    monkeypatch.setattr("Spracherwerb.learning.voice.app_config.disable_tts", True)
    voice = Voice(voice_name="Royston Min")
    voice._provider = provider
    return voice._make_config()


def test_coqui_gets_the_speaker_name(monkeypatch):
    assert _config_for(TTSProviderType.COQUI, monkeypatch).voice == "Royston Min"


@pytest.mark.parametrize("provider", [p for p in TTSProviderType if p != TTSProviderType.COQUI])
def test_other_providers_use_their_configured_voice(provider, monkeypatch):
    assert _config_for(provider, monkeypatch).voice is None
