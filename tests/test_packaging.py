"""Verify the artifact, including files that are only read by Orca at runtime."""

from pathlib import Path
from zipfile import ZipFile

import pytest
from build_wheel import build
from check_coverage import source_paths
from check_types import PLUGIN
from verify_wheel import verify


def test_wheel_contents_and_release_tag(tmp_path: Path) -> None:
    wheel = build(PLUGIN, tmp_path, "010120260000")
    version = wheel.name.split("-")[1]
    verify(wheel, f"v{version}")
    with pytest.raises(ValueError, match="does not match"):
        verify(wheel, "v999.0")
    with ZipFile(wheel) as archive:
        assert {path for path in archive.namelist() if path.endswith(".py")} == set(source_paths())
        for path, source in source_paths().items():
            if path.endswith("/build_info.py"):
                assert b"010120260000" in archive.read(path)
                continue
            assert archive.read(path) == Path(source).read_bytes()
            if path.endswith("/__init__.py"):
                for asset in Path(source).parent.rglob("*"):
                    if asset.is_file() and asset.suffix in {
                        ".json",
                        ".svg",
                        ".html",
                        ".css",
                        ".js",
                        ".stl",
                        ".png",
                    }:
                        packaged = Path(path).parent / asset.relative_to(Path(source).parent)
                        assert archive.read(packaged.as_posix()) == asset.read_bytes()
