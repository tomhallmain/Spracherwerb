import importlib.util
import os
import sys

# tests/ is not a package, so the shared doubles are registered by path.
_spec = importlib.util.spec_from_file_location(
    "llm_fakes", os.path.join(os.path.dirname(__file__), "fakes.py"))
_fakes = importlib.util.module_from_spec(_spec)
sys.modules["llm_fakes"] = _fakes
_spec.loader.exec_module(_fakes)
