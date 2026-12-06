"""Generate pdoc HTML for the Orca plugin code using the actual wheel layouts."""

import argparse
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

from build_wheel import build


PROJECT_ROOT = Path(__file__).resolve().parents[1]
"""Location of the project sources and default documentation output."""


def build_docs(output: Path) -> None:
    """Render both entry points and all implementation modules in the collection.

    pdoc imports packages to resolve annotations and cross-references. Provide
    only the Orca types and decorator needed to import the page classes. Use
    wheel contents so component paths match the actual installation, and
    document the shared implementation once under the collection.
    """
    import pdoc
    from pdoc import render

    orca = ModuleType("orca")
    orca.base = type("PluginBase", (), {})
    orca.pages = SimpleNamespace(PagesPluginCapabilityBase=type("PagesPluginCapabilityBase", (), {}))
    orca.plugin = lambda cls: cls

    with TemporaryDirectory() as temporary_directory:
        temporary = Path(temporary_directory)
        installed = temporary / "site-packages"
        for project in ("k3d-calibrators", "max-flowrate"):
            wheel = build(PROJECT_ROOT / "plugins" / project, temporary)
            with ZipFile(wheel) as archive:
                archive.extractall(installed)

        with patch.dict(sys.modules, {"orca": orca}), patch.object(sys, "path", [str(installed), *sys.path]):
            render.configure(docformat="markdown", show_source=False)
            pdoc.pdoc("k3d_calibrators", "k3d_max_flowrate",
                      r"!^k3d_max_flowrate\.(common|max_flowrate)(\.|$)", output_directory=output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=PROJECT_ROOT / "build" / "api")
    build_docs(parser.parse_args().out)
