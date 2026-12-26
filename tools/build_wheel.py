"""Build the Orca collection using the same Hatchling backend as uv build."""

import argparse
import tomllib
from pathlib import Path

from hatchling.builders.wheel import WheelBuilder

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins/k3d-kalibrators"
PACKAGE = "k3d_kalibrators"


def component_paths() -> dict[str, Path]:
    with (PLUGIN / "pyproject.toml").open("rb") as source:
        components = tomllib.load(source)["tool"]["k3d-wheel"]["components"]
    return {name: (PLUGIN / path).resolve() for name, path in components.items()}


def package_files(pattern: str = "*") -> dict[str, Path]:
    """Map installed paths back to the checkout, independently of Hatchling's file selection."""
    roots = {PACKAGE: PLUGIN / PACKAGE}
    roots.update({f"{PACKAGE}/{name}": root for name, root in component_paths().items()})
    return {
        f"{prefix}/{path.relative_to(root).as_posix()}": path
        for prefix, root in roots.items()
        for path in sorted(root.rglob(pattern))
        if path.is_file()
    }


def module_names() -> dict[str, str]:
    modules = {}
    for path, source in package_files("*.py").items():
        module = path.removesuffix(".py").removesuffix("/__init__").replace("/", ".")
        modules[source.relative_to(ROOT).as_posix()] = module
    return modules


def build(plugin_directory: Path, output_directory: Path, build_id: str | None = None) -> Path:
    """Return the wheel path. Tests can supply a repeatable build stamp."""
    with (plugin_directory / "pyproject.toml").open("rb") as source:
        config = tomllib.load(source)
    if build_id is not None:
        config["tool"]["hatch"]["build"]["hooks"]["custom"]["build-id"] = build_id
    builder = WheelBuilder(str(plugin_directory.resolve()), config=config)
    return Path(next(builder.build(directory=str(output_directory.resolve()))))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plugin", type=Path)
    parser.add_argument(
        "--out",
        type=Path,
        help="Output directory (default: build/wheels/<project>)",
    )
    arguments = parser.parse_args()
    output = arguments.out or ROOT / "build" / "wheels" / arguments.plugin.resolve().name
    print(build(arguments.plugin, output))
