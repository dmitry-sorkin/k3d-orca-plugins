"""Verify the artifact, including files that are only read by Orca at runtime."""

import re
import tomllib
from pathlib import Path
from runpy import run_path
from zipfile import ZipFile

import pytest
from build_wheel import PACKAGE, PLUGIN, build, package_files
from k3d_kalibrators.common.build_info import BUILD_ID, VERSION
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
