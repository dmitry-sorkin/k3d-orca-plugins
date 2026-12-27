"""Build the Orca collection using the same Hatchling backend as uv build."""

import argparse
import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from hatchling.builders.wheel import WheelBuilder

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins/k3d-kalibrators"
PACKAGE = "k3d_kalibrators"


@dataclass(frozen=True)
class Nightly:
    """Identify a build by its workflow run and the exact source commit."""

    run_number: int
    sha: str

    def __post_init__(self) -> None:
        if self.run_number < 1 or not re.fullmatch(r"[a-f0-9]{40}", self.sha):
            raise ValueError("Expected a positive workflow run number and a full Git SHA")

    @classmethod
    def from_environment(cls) -> "Nightly":
        return cls(int(os.environ["GITHUB_RUN_NUMBER"]), os.environ["GITHUB_SHA"])

    @property
    def short_sha(self) -> str:
        return self.sha[:12]

    def version(self, base: str) -> str:
        """Keep the project's public version and order local builds numerically."""
        return f"{base}+nightly.{self.run_number}.g{self.short_sha}"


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


def build(
    plugin_directory: Path,
    output_directory: Path,
    build_id: str | None = None,
    *,
    nightly: Nightly | None = None,
) -> Path:
    """Build from an in-memory config so nightly versions never change the checkout."""
    with (plugin_directory / "pyproject.toml").open("rb") as source:
        config = tomllib.load(source)
    if nightly:
        config["project"]["version"] = nightly.version(config["project"]["version"])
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
    parser.add_argument(
        "--nightly",
        action="store_true",
        help="Add a local version from GITHUB_RUN_NUMBER and GITHUB_SHA",
    )
    arguments = parser.parse_args()
    output = arguments.out or ROOT / "build" / "wheels" / arguments.plugin.resolve().name
    nightly = Nightly.from_environment() if arguments.nightly else None
    print(build(arguments.plugin, output, nightly=nightly))
