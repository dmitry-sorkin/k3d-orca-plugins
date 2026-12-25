"""Build a dependency-free Orca plugin wheel from its pyproject and package."""

import argparse
import base64
import csv
from datetime import datetime
from hashlib import sha256
from io import StringIO
from pathlib import Path
import re
import tomllib
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def package_files(source: Path, destination: Path) -> dict[str, bytes]:
    """Read an importable package and its resources under the target wheel path."""
    if not (source / "__init__.py").is_file():
        raise ValueError(f"Expected the importable package in {source}")
    return {
        (destination / path.relative_to(source)).as_posix(): path.read_bytes()
        for path in sorted(source.rglob("*"))
        if path.is_file() and "__pycache__" not in path.parts and path.suffix not in {".pyc", ".pyo"}
    }


def build(plugin_directory: Path, output_directory: Path, build_id: str | None = None) -> Path:
    """Build a pure Python Orca wheel from project metadata and configured components.

    Component source directories become private subpackages under the entry
    point. Everything under a component travels together, including nested
    Python modules, WebView assets and catalogs.
    """
    with (plugin_directory / "pyproject.toml").open("rb") as source:
        configuration = tomllib.load(source)
    project = configuration["project"]
    distribution = re.sub(r"[-_.]+", "_", project["name"]).lower()
    version = project["version"]
    build_id = build_id or datetime.now().strftime("%d%m%Y%H%M")
    package = plugin_directory / distribution
    dist_info = f"{distribution}-{version}.dist-info"
    files = package_files(package, Path(distribution))
    # A collection may ship calculator modules maintained in sibling projects.
    # Keep them private to the collection so they cannot register another entry point.
    components = configuration.get("tool", {}).get("k3d-wheel", {}).get("components", {})
    for name, source in components.items():
        if not re.fullmatch(r"[a-z_][a-z0-9_]*", name):
            raise ValueError(f"Invalid component package name: {name}")
        component_files = package_files(plugin_directory / source, Path(distribution) / name)
        if files.keys() & component_files.keys():
            raise ValueError(f"Component would overwrite a file: {name}")
        files.update(component_files)
    if "common" in components:
        files[(Path(distribution) / "common" / "build_info.py").as_posix()] = (
            '"""Generated build stamp."""\n\n'
            f'BUILD_ID = "{build_id}"\n'
            f'VERSION = "{version}"\n'
        ).encode()
    metadata = [
        "Metadata-Version: 2.4", f"Name: {project['name']}", f"Version: {version}",
        f"Summary: {project['description']}", f"Requires-Python: {project['requires-python']}",
        f"License-Expression: {project['license']}",
    ]
    for filename in project.get("license-files", []):
        metadata.append(f"License-File: {filename}")
        files[f"{dist_info}/licenses/{filename}"] = (plugin_directory / filename).read_bytes()
    files[f"{dist_info}/METADATA"] = ("\n".join(metadata) + "\n\n").encode()
    files[f"{dist_info}/WHEEL"] = b"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
    files[f"{dist_info}/top_level.txt"] = (distribution + "\n").encode()
    record_name = f"{dist_info}/RECORD"
    record = StringIO(newline="")
    writer = csv.writer(record, lineterminator="\n")
    for filename, content in files.items():
        digest = base64.urlsafe_b64encode(sha256(content).digest()).decode().rstrip("=")
        writer.writerow((filename, "sha256=" + digest, len(content)))
    writer.writerow((record_name, "", ""))
    files[record_name] = record.getvalue().encode()
    output_directory.mkdir(parents=True, exist_ok=True)
    destination = output_directory / f"{distribution}-{version}-py3-none-any.whl"
    with ZipFile(destination, "w") as wheel:
        for filename, content in files.items():
            entry = ZipInfo(filename)
            entry.compress_type = ZIP_DEFLATED
            entry.external_attr = 0o644 << 16
            wheel.writestr(entry, content)
    return destination


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plugin", type=Path)
    parser.add_argument("--out", type=Path, help="Output directory (default: build/wheels/<project>)")
    arguments = parser.parse_args()
    output = arguments.out or PROJECT_ROOT / "build" / "wheels" / arguments.plugin.resolve().name
    print(build(arguments.plugin, output))
