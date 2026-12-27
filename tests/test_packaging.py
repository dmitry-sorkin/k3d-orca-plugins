"""Verify the artifact, including files that are only read by Orca at runtime."""

import re
import tomllib
from pathlib import Path
from runpy import run_path
from unittest.mock import patch
from zipfile import ZipFile

import pytest
from build_wheel import PACKAGE, PLUGIN, Nightly, build, package_files
from hatchling.builders.wheel import WheelBuilder
from k3d_kalibrators.common.build_info import BUILD_ID, VERSION
from packaging.version import Version
from verify_wheel import verify


def test_wheel_contents_and_release_tag(tmp_path: Path) -> None:
    build_id = "010120260000"
    wheel = build(PLUGIN, tmp_path, build_id)
    version = wheel.name.split("-")[1]
    verify(wheel, f"v{version}")
    with pytest.raises(ValueError, match="does not match"):
        verify(wheel, "v999.0")
    extensions = {".py", ".json", ".svg", ".html", ".css", ".js", ".stl", ".png"}
    sources = {path: src for path, src in package_files().items() if src.suffix in extensions}
    with ZipFile(wheel) as archive:
        assert {path for path in archive.namelist() if path.startswith(f"{PACKAGE}/")} == set(
            sources,
        )
        for path, source in sources.items():
            if path == f"{PACKAGE}/common/build_info.py":
                info = run_path(archive.extract(path, tmp_path))
                assert info["BUILD_ID"] == build_id
                assert info["VERSION"] == version
            else:
                assert archive.read(path) == source.read_bytes()


def test_required_wheel_assets_and_version(tmp_path: Path) -> None:
    with (PLUGIN / "pyproject.toml").open("rb") as source:
        version = tomllib.load(source)["project"]["version"]
    with ZipFile(build(PLUGIN, tmp_path)) as archive:
        paths = set(archive.namelist())
        for package in (
            "ui",
            "max_flowrate/ui",
            "pressure_advance/ui",
            "retraction/ui",
            "accuracy/ui",
        ):
            for language in ("en", "ru"):
                assert f"{PACKAGE}/{package}/i18n/{language}.json" in paths
        for directory in ("ui/assets", "common/calibration_view"):
            for extension in ("html", "css", "js"):
                assert f"{PACKAGE}/{directory}/page.{extension}" in paths
    assert re.fullmatch(r"\d{12}", BUILD_ID)
    assert version == VERSION


@pytest.mark.parametrize(
    ("pure", "tag"),
    [(False, "py3-none-any"), (True, "py3-none-linux_x86_64")],
)
def test_portable_filename_cannot_hide_a_platform_wheel(
    tmp_path: Path,
    pure: bool,
    tag: str,
) -> None:
    """Let Hatchling produce a valid RECORD, then change only the advertised filename."""
    settings = WheelBuilder(str(PLUGIN)).get_default_build_data()
    settings.update(pure_python=pure, tag=tag)
    with patch.object(WheelBuilder, "get_default_build_data", return_value=settings):
        artifact = build(PLUGIN, tmp_path / "built")
    wheel = artifact.rename(tmp_path / f"{PACKAGE}-{VERSION}-py3-none-any.whl")
    with pytest.raises(ValueError, match="portable"):
        verify(wheel)


@pytest.fixture
def nightly(monkeypatch: pytest.MonkeyPatch) -> Nightly:
    monkeypatch.setenv("GITHUB_RUN_NUMBER", "142")
    monkeypatch.setenv("GITHUB_SHA", "abcdef01" * 5)
    return Nightly.from_environment()


@pytest.mark.parametrize(("run", "sha"), [(0, "a" * 40), (1, "123abc"), (2, "z" * 40)])
def test_bad_nightly_identity(run: int, sha: str) -> None:
    with pytest.raises(ValueError, match="workflow run"):
        Nightly(run, sha)


def test_nightly_wheel_is_versioned_without_changing_the_project(
    tmp_path: Path,
    nightly: Nightly,
) -> None:
    metadata = PLUGIN / "pyproject.toml"
    original = metadata.read_text()
    base = tomllib.loads(original)["project"]["version"]
    expected = f"{base}+nightly.{nightly.run_number}.g{nightly.sha[:12]}"
    wheel = build(PLUGIN, tmp_path, nightly=nightly)
    assert wheel.name == f"{PACKAGE}-{expected}-py3-none-any.whl"
    assert metadata.read_text() == original
    verify(wheel, nightly=nightly)
    with ZipFile(wheel) as archive:
        info = run_path(archive.extract(f"{PACKAGE}/common/build_info.py", tmp_path))
        assert info["VERSION"] == expected
    with pytest.raises(ValueError, match="filename"):
        verify(wheel, f"v{base}")
    with pytest.raises(ValueError, match="filename"):
        verify(wheel, nightly=Nightly(nightly.run_number + 1, nightly.sha))
    with pytest.raises(ValueError, match="filename"):
        verify(wheel, nightly=Nightly(nightly.run_number, "f" * 40))
    with pytest.raises(ValueError, match="tagged release"):
        verify(wheel, f"v{base}", nightly=nightly)
    verify(build(PLUGIN, tmp_path), f"v{base}")


def test_nightly_order_is_independent_of_hash_order() -> None:
    older = Nightly(99, "f" * 40)
    newer = Nightly(100, "a" * 40)
    base = "1.5b0"
    assert (
        Version("1.5-beta")
        < Version(older.version(base))
        < Version(newer.version(base))
        < Version("1.5b1")
    )
