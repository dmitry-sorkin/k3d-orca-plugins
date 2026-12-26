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

from build_wheel import PACKAGE, PLUGIN, Nightly
from packaging.utils import parse_wheel_filename
from packaging.version import Version

PORTABLE_TAG = "py3-none-any"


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


def verify(
    wheel: Path,
    tag: str | None = None,
    *,
    nightly: Nightly | None = None,
) -> None:
    """Verify one regular or nightly artifact against the source, tag and embedded stamp."""
    if nightly and tag is not None:
        raise ValueError("A nightly cannot be a tagged release")
    project = tomllib.loads((PLUGIN / "pyproject.toml").read_text())["project"]
    name, version, build, tags = parse_wheel_filename(wheel.name)
    base = project["version"]
    expected = nightly.version(base) if nightly else base
    if name != project["name"] or str(version) != expected or build:
        raise ValueError("Wheel filename disagrees with project metadata")
    if tag is not None and (not tag.startswith("v") or Version(tag[1:]) != version):
        raise ValueError(f"Tag {tag!r} does not match version {version}")
    if {str(item) for item in tags} != {PORTABLE_TAG}:
        raise ValueError("Expected a portable pure Python wheel")
    info = f"k3d_kalibrators-{version}.dist-info"
    with ZipFile(wheel) as archive:
        headers = BytesParser().parsebytes(archive.read(f"{info}/WHEEL"))
        pure = headers.get_all("Root-Is-Purelib") == ["true"]
        if not pure or headers.get_all("Tag") != [PORTABLE_TAG]:
            raise ValueError("Expected portable pure Python wheel metadata")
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
        stamp = archive.read(f"{PACKAGE}/common/build_info.py").decode("utf-8").splitlines()
        if f'VERSION = "{expected}"' not in stamp:
            raise ValueError("Embedded plugin version disagrees with wheel")
        verify_record(archive, f"{info}/RECORD")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    channel = parser.add_mutually_exclusive_group()
    channel.add_argument("--tag")
    channel.add_argument("--nightly", action="store_true")
    args = parser.parse_args()
    (wheel_path,) = args.directory.glob("*.whl")
    nightly = Nightly.from_environment() if args.nightly else None
    verify(wheel_path, args.tag, nightly=nightly)
