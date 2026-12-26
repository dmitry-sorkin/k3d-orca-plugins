"""Resolve sibling packages under the import names used by the installed wheel."""

import json
import subprocess
import sys
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins/k3d-kalibrators"


def module_names() -> dict[str, str]:
    with (PLUGIN / "pyproject.toml").open("rb") as source:
        components = tomllib.load(source)["tool"]["k3d-wheel"]["components"]
    package = "k3d_kalibrators"
    roots = {package: PLUGIN / package}
    roots.update(
        {f"{package}.{name}": (PLUGIN / path).resolve() for name, path in components.items()}
    )
    result: dict[str, str] = {}
    for prefix, root in roots.items():
        for path in sorted(root.rglob("*.py")):
            parts = path.relative_to(root).with_suffix("").parts
            if parts[-1] == "__init__":
                parts = parts[:-1]
            result[path.relative_to(ROOT).as_posix()] = ".".join([prefix, *parts])
    return result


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
