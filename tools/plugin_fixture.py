"""Load the assembled plugin outside Orca for documentation and tests."""

import sys
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

if __package__:
    from .build_wheel import build
else:
    from build_wheel import build

PROJECT_ROOT = Path(__file__).resolve().parents[1]
"""Location of the project sources and default documentation output."""


def identity(cls: type) -> type:
    return cls


@contextmanager
def installed_plugin() -> Generator[SimpleNamespace, None, None]:
    """Expose the collection exactly as installed, with a minimal Orca host for local tooling."""
    orca = SimpleNamespace(
        base=type("PluginBase", (), {}),
        ExecutionResult=type("ExecutionResult", (), {}),
        pages=SimpleNamespace(PagesPluginCapabilityBase=type("PagesPluginCapabilityBase", (), {})),
        slicing=SimpleNamespace(
            Step=SimpleNamespace(psGCodePostProcess="psGCodePostProcess"),
            SlicingPipelineContext=type("SlicingPipelineContext", (), {}),
            SlicingPipelineCapabilityBase=type("SlicingPipelineCapabilityBase", (), {}),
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
            for module in list(sys.modules):
                if module == "k3d_kalibrators" or module.startswith("k3d_kalibrators."):
                    del sys.modules[module]
            yield orca
