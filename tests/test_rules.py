"""Negative cases for repository checks."""

import ast
from pathlib import Path

import pytest
from check_project import check_annotations, check_layer, dependencies, translations


@pytest.mark.parametrize(
    ("package", "source"),
    [
        ("k3d_kalibrators.common", "import k3d_kalibrators"),
        ("k3d_kalibrators.common", "from ..max_flowrate import parameters"),
        ("k3d_kalibrators.retraction.gcode", "from ...pressure_advance import parameters"),
        ("k3d_kalibrators.accuracy.calculation", "import orca.host"),
        ("k3d_kalibrators.max_flowrate.domain", "from ..ui import controller"),
    ],
)
def test_bad_imports_are_rejected(package: str, source: str) -> None:
    (dependency,) = dependencies(ast.parse(source), package)
    with pytest.raises(ValueError, match="imports"):
        check_layer(package, dependency, {"common", "max_flowrate", "accuracy", "retraction"})


def test_translation_keys_are_unique(tmp_path: Path) -> None:
    path = tmp_path / "en.json"
    path.write_text('{"label":"A","label":"B"}', encoding="utf-8")
    with pytest.raises(ValueError, match="Duplicate"):
        translations(path)


@pytest.mark.parametrize(
    "content",
    [
        "x: list[object]",
        "def f() -> 'object': ...",
        "x=1  # noqa",
        "x=1  # type: ignore",
    ],
)
def test_annotation_and_suppression_policy(tmp_path: Path, content: str) -> None:
    path = tmp_path / "example.py"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError):
        check_annotations(path, ast.parse(content))
