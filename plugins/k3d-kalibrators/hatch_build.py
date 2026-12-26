"""Map the sibling calibrators into Orca's single importable package."""

import json
import re
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from hatchling.builders.config import BuilderConfig
from hatchling.builders.hooks.plugin.interface import BuildHookInterface
from typing_extensions import override


class CollectionHook(BuildHookInterface[BuilderConfig]):
    @override
    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        root = Path(self.root)
        with (root / "pyproject.toml").open("rb") as source:
            components = tomllib.load(source)["tool"]["k3d-wheel"]["components"]
        files = build_data["force_include"]
        for name, directory in components.items():
            package = root / directory
            if (
                not re.fullmatch(r"[a-z_][a-z0-9_]*", name)
                or not (package / "__init__.py").is_file()
            ):
                raise ValueError(f"Invalid component package: {name}")
            target = Path("k3d_kalibrators") / name
            if (root / target).exists():
                raise ValueError(f"Component would overwrite a package: {name}")
            for path in package.rglob("*"):
                if path.is_file() and path.suffix in {
                    ".py",
                    ".css",
                    ".js",
                    ".html",
                    ".json",
                    ".png",
                    ".stl",
                    ".svg",
                }:
                    destination = (target / path.relative_to(package)).as_posix()
                    if destination != "k3d_kalibrators/common/build_info.py":
                        files[str(path.resolve())] = destination

        self.staging = TemporaryDirectory()
        stamp = Path(self.staging.name) / "build_info.py"
        build_id = self.config.get("build-id") or datetime.now(UTC).astimezone().strftime(
            "%d%m%Y%H%M",
        )
        stamp.write_text(
            f'"""Generated build stamp."""\n\nBUILD_ID = {json.dumps(build_id)}\n'
            f'VERSION = "{self.metadata.version}"\n',
            encoding="utf-8",
            newline="\n",
        )
        files[str(stamp)] = "k3d_kalibrators/common/build_info.py"

    @override
    def finalize(self, version: str, build_data: dict[str, Any], artifact_path: str) -> None:
        self.staging.cleanup()
