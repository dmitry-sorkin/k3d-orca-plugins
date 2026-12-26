"""Generate pdoc HTML for the Orca plugin code using the actual wheel layouts."""

import argparse
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

from build_wheel import build

PROJECT_ROOT = Path(__file__).resolve().parents[1]
"""Location of the project sources and default documentation output."""


def identity(cls: type) -> type:
    return cls


def build_docs(output: Path) -> None:
    """Render the collection entry point and all implementation modules.

    pdoc imports packages to resolve annotations and cross-references. Provide
    only the Orca types and decorator needed to import the page classes. Use
    wheel contents so component paths match the actual installation, and
    document the shared implementation once under the collection.
    """
    import pdoc
    from pdoc import render

    orca = SimpleNamespace(
        base=type("PluginBase", (), {}),
        pages=SimpleNamespace(PagesPluginCapabilityBase=type("PagesPluginCapabilityBase", (), {})),
        slicing=SimpleNamespace(
            SlicingPipelineCapabilityBase=type("SlicingPipelineCapabilityBase", (), {})
        ),
        plugin=identity,
    )

    with TemporaryDirectory() as temporary_directory:
        temporary = Path(temporary_directory)
        installed = temporary / "site-packages"
        wheel = build(PROJECT_ROOT / "plugins" / "k3d-kalibrators", temporary)
        with ZipFile(wheel) as archive:
            archive.extractall(installed)

        with (
            patch.dict(sys.modules, {"orca": orca}),
            patch.object(sys, "path", [str(installed), *sys.path]),
        ):
            render.configure(docformat="markdown", show_source=False)
            pdoc.pdoc("k3d_kalibrators", output_directory=output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=PROJECT_ROOT / "build" / "api")
    build_docs(parser.parse_args().out)
