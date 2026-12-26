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
                / ("pyrefly.exe" if sys.platform == "win32" else "pyrefly"),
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
        checks = [
            [
                *command,
                "--python-version",
                "3.11",
                "conftest.py",
                "tools",
                "tests",
                "typings",
                "plugins/k3d-kalibrators/hatch_build.py",
                *(str(path.relative_to(ROOT)) for path in sorted(ROOT.glob("plugins/*/tests"))),
            ],
        ]
        checks.extend(
            [
                *command,
                "--python-platform",
                platform,
                *modules,
            ]
            for platform in ("linux", "darwin", "win32")
        )
        results = [
            subprocess.run(args, cwd=ROOT, check=False)  # noqa: S603 - fixed executable and local project paths
            for args in checks
        ]
        return int(any(result.returncode for result in results))


if __name__ == "__main__":
    sys.exit(check())
