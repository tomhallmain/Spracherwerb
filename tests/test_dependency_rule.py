"""lib and extensions are independent of the application.

lib imports nothing else from this repo, extensions only lib. The imports are
read from the source, which also covers those inside functions.
"""

import ast
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
_ALLOWED = {"lib": {"lib"}, "extensions": {"extensions", "lib"}}


def _own_top_level_names():
    """Every module or package importable from the repo root or from src."""
    names = {"src"}
    for folder in (_ROOT, _ROOT / "src"):
        if not folder.is_dir():
            continue
        names |= {path.stem for path in folder.glob("*.py")}
        names |= {path.name for path in folder.iterdir()
                  if path.is_dir() and path.name.isidentifier() and any(path.glob("*.py"))}
    return names


def _imported_top_level_names(path):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
        if isinstance(node, ast.Import):
            yield from (alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            yield node.module.split(".")[0]


def _source_files():
    """The repo's own files; a virtual environment beside them is left out."""
    yield from _ROOT.glob("*.py")
    for name in sorted(_own_top_level_names()):
        yield from (_ROOT / name).rglob("*.py")


@pytest.mark.parametrize("package", sorted(_ALLOWED))
def test_shared_packages_do_not_import_the_application(package):
    forbidden = _own_top_level_names() - _ALLOWED[package]
    assert "Spracherwerb" in forbidden
    found = [
        f"{path.relative_to(_ROOT)}: {name}"
        for path in sorted((_ROOT / package).rglob("*.py"))
        for name in _imported_top_level_names(path) if name in forbidden
    ]
    assert found == []


def test_nothing_is_imported_through_src():
    """`import src.x` would load a second copy of x, singletons included."""
    found = [str(path.relative_to(_ROOT)) for path in _source_files()
             if "src" in _imported_top_level_names(path)]
    assert found == []
