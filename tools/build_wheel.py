"""Build the Orca collection using the same Hatchling backend as uv build."""

import argparse
import tomllib
from pathlib import Path

from hatchling.builders.wheel import WheelBuilder

PROJECT_ROOT = Path(__file__).resolve().parents[1]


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
        "--out", type=Path, help="Output directory (default: build/wheels/<project>)"
    )
    arguments = parser.parse_args()
    output = arguments.out or PROJECT_ROOT / "build" / "wheels" / arguments.plugin.resolve().name
    print(build(arguments.plugin, output))
