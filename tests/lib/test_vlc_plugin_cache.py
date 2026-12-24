"""When the VLC plugin cache check runs at all."""

import pytest

from lib import vlc_plugin_cache


@pytest.fixture
def searches(monkeypatch):
    """Records each search for VLC, the first thing a check does."""
    found = []
    monkeypatch.setattr(vlc_plugin_cache, "_ensure_ran", False)
    monkeypatch.setattr(vlc_plugin_cache, "find_vlc_paths",
                        lambda: found.append(True) or (None, None))
    for name in ("SPRACHERWERB_SKIP_VLC_PLUGIN_CACHE_FIX", "MUSE_SKIP_VLC_PLUGIN_CACHE_FIX"):
        monkeypatch.delenv(name, raising=False)
    return found


def test_it_runs_once(searches):
    vlc_plugin_cache.ensure_vlc_plugin_cache_if_stale()
    vlc_plugin_cache.ensure_vlc_plugin_cache_if_stale()
    assert searches == [True]


def test_the_caller_can_turn_it_off(searches):
    vlc_plugin_cache.ensure_vlc_plugin_cache_if_stale(False)
    assert searches == []


def test_the_environment_can_turn_it_off(searches, monkeypatch):
    monkeypatch.setenv("SPRACHERWERB_SKIP_VLC_PLUGIN_CACHE_FIX", "1")
    vlc_plugin_cache.ensure_vlc_plugin_cache_if_stale(True)
    assert searches == []
