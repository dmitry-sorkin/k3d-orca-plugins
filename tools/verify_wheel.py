"""Check the exact artifact that will be installed or attached to the release."""

import argparse
import base64
import csv
import hashlib
import io
import tomllib
from email.parser import BytesParser
from pathlib import Path
from zipfile import ZipFile

from packaging.utils import parse_wheel_filename
from packaging.version import Version

PLUGIN = Path(__file__).resolve().parents[1] / "plugins/k3d-kalibrators"


def verify_record(archive: ZipFile, record: str) -> None:
    entries = archive.namelist()
    rows = list(csv.reader(io.StringIO(archive.read(record).decode())))
    if sorted(row[0] for row in rows) != sorted(entries) or len(set(entries)) != len(entries):
        raise ValueError("Missing or duplicate wheel entries")
    for path, digest, size in rows:
        if path == record:
            continue
        data = archive.read(path)
        checksum = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
        if digest != f"sha256={checksum}" or size != str(len(data)):
            raise ValueError(f"Incorrect RECORD entry for {path}")


def verify(wheel: Path, tag: str | None = None) -> None:
    project = tomllib.loads((PLUGIN / "pyproject.toml").read_text())["project"]
    name, version, build, tags = parse_wheel_filename(wheel.name)
    if name != project["name"] or str(version) != project["version"] or build:
        raise ValueError("Wheel filename disagrees with project metadata")
    if tag and (not tag.startswith("v") or Version(tag[1:]) != version):
        raise ValueError(f"Tag {tag!r} does not match version {version}")
    if {str(item) for item in tags} != {"py3-none-any"}:
        raise ValueError("Expected a portable pure Python wheel")
    info = f"k3d_kalibrators-{version}.dist-info"
    with ZipFile(wheel) as archive:
        metadata = BytesParser().parsebytes(archive.read(f"{info}/METADATA"))
        if (
            metadata["Name"] != name
            or metadata["Version"] != str(version)
            or metadata["Requires-Dist"]
        ):
            raise ValueError("Invalid collection metadata or unexpected runtime dependencies")
        if metadata["Requires-Python"] != project["requires-python"]:
            raise ValueError("Unexpected Python version requirement")
        if archive.read(f"{info}/licenses/LICENSE") != (PLUGIN / "LICENSE").read_bytes():
            raise ValueError("Incorrect license")
        verify_record(archive, f"{info}/RECORD")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--tag")
    args = parser.parse_args()
    (wheel_path,) = args.directory.glob("*.whl")
    verify(wheel_path, args.tag)
