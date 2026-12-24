"""What importing the package does, and does not, load."""

import ast
from pathlib import Path

import pytest

import Spracherwerb
import Spracherwerb.learning.session_controller  # noqa: F401
from Spracherwerb.learning.activity_registry import ActivityRegistry
from Spracherwerb.learning.activity_types import ActivityType


def test_the_top_level_package_imports_nothing():
    """It runs before any submodule, so an import here could load config
    before the tests have redirected it."""
    tree = ast.parse(Path(Spracherwerb.__file__).read_text(encoding="utf-8"))
    assert not any(isinstance(node, (ast.Import, ast.ImportFrom)) for node in ast.walk(tree))


@pytest.mark.parametrize("activity_type", list(ActivityType))
def test_every_activity_is_registered_with_the_session_controller(activity_type):
    assert ActivityRegistry.is_implemented(activity_type)
