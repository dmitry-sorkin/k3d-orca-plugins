"""Check transitive dependencies under the package names Orca actually imports."""

from build_wheel import ROOT
from importlinter.cli import lint_imports
from plugin_fixture import installed_plugin

if __name__ == "__main__":
    with installed_plugin():
        raise SystemExit(
            lint_imports(
                config_filenames=(str(ROOT / "pyproject.toml"),),
                no_cache=True,
                no_logo=True,
            ),
        )
