"""Verify the artifact, including files that are only read by Orca at runtime."""

from pathlib import Path
from zipfile import ZipFile

import pytest
from build_wheel import PACKAGE, PLUGIN, build, package_files
from verify_wheel import verify


def test_wheel_contents_and_release_tag(tmp_path: Path) -> None:
    wheel = build(PLUGIN, tmp_path, "010120260000")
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
                assert b"010120260000" in archive.read(path)
            else:
                assert archive.read(path) == source.read_bytes()
