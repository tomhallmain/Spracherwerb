import importlib.util
import os
import sys

import pytest

# tests/ is not a package, so the shared doubles are registered by path.
_spec = importlib.util.spec_from_file_location(
    "llm_fakes", os.path.join(os.path.dirname(__file__), "fakes.py"))
_fakes = importlib.util.module_from_spec(_spec)
sys.modules["llm_fakes"] = _fakes
_spec.loader.exec_module(_fakes)


@pytest.fixture(autouse=True)
def _fresh_llm_state():
    """The client, failure counts, health cache, request gates and the
    decrypted API key are process-wide."""
    from utils.llm_config import clear_llm_client
    from utils.llm_secrets import forget_cached_api_key

    clear_llm_client()
    forget_cached_api_key()
    yield
    clear_llm_client()
    forget_cached_api_key()
