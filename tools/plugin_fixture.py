"""Load the assembled plugin outside Orca for documentation and tests."""

import sys
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Generic, TypeVar
from unittest.mock import patch
from zipfile import ZipFile

if TYPE_CHECKING:
    from orca.pages import PagesPluginCapabilityBase

_Page = TypeVar("_Page", bound="PagesPluginCapabilityBase")

if __package__:
    from .build_wheel import PLUGIN, build
else:
    from build_wheel import PLUGIN, build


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
        wheel = build(PLUGIN, temporary)
        with ZipFile(wheel) as archive:
            archive.extractall(installed)

        with (
            patch.dict(sys.modules, {"orca": orca}),
            patch.object(
                sys,
                "path",
                [
                    str(installed),
                    *sys.path,
                ],
            ),
        ):
            for module in list(sys.modules):
                if module == "k3d_kalibrators" or module.startswith("k3d_kalibrators."):
                    del sys.modules[module]
            yield orca


class RecordingPage:
    """Stand in for the native page base before importing the wheel."""

    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []

    def post_message(self, message: dict[str, Any]) -> None:
        self.messages.append(message)


class View(Generic[_Page]):
    """Send WebView messages to a real page and inspect the fake host's replies."""

    def __init__(self, page: _Page) -> None:
        self.page = page
        self.messages: list[dict[str, Any]] = vars(page)["messages"]

    @property
    def last(self) -> dict[str, Any]:
        return self.messages[-1]

    def send(self, action: str, **payload: Any) -> dict[str, Any]:
        count = len(self.messages)
        self.page.on_message({"type": action, **payload})
        if len(self.messages) == count:
            raise AssertionError(f"No reply to {action}")
        return self.last

    def latest(self, kind: str) -> dict[str, Any]:
        return next(item for item in reversed(self.messages) if item["type"] == kind)
