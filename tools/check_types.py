"""Resolve sibling packages under the import names used by the installed wheel."""

import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from build_wheel import ROOT, module_names


def check() -> int:
    modules = module_names()
    with TemporaryDirectory() as directory:
        mapping = Path(directory) / "modules.json"
        mapping.write_text(json.dumps(modules), encoding="utf-8")
        command = [
            str(
                Path(sys.executable).parent
                / ("pyrefly.exe" if sys.platform == "win32" else "pyrefly")
            ),
            "check",
            "--config",
            "pyproject.toml",
            "--module-names",
            str(mapping),
            "--python-interpreter-path",
            sys.executable,
            "--output-format",
            "min-text",
        ]
        # Only host doubles use dynamically populated containers and untyped callbacks.
        development = [*command, "--python-version", "3.11"]
        checks = [
            [*development, "tools", "tests", "plugins/k3d-kalibrators/hatch_build.py", "typings"],
            [
                *development,
                "--ignore",
                "implicit-any-lambda",
                "--ignore",
                "implicit-any-empty-container",
                "plugins/max-flowrate/tests",
                "plugins/k3d-kalibrators/tests",
            ],
        ]
        checks.extend(
            [*command, "--python-platform", platform, *modules]
            for platform in ("linux", "darwin", "win32")
        )
        return max(subprocess.run(args, cwd=ROOT, check=False).returncode for args in checks)  # noqa: S603 - fixed executable and local project paths


if __name__ == "__main__":
    sys.exit(check())
