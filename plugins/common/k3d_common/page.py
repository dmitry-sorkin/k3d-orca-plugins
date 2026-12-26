"""Forward Orca's dedicated page callbacks to a single calibration form."""

from collections.abc import Callable
from typing import Any

import orca

from .calibrator import CalibrationController
from .compat import override


class CalibrationPage(orca.pages.PagesPluginCapabilityBase):
    """Use the same controller for a standalone page and a catalog route."""

    name: str
    controller_type: Callable[[Callable[[dict[str, Any]], None]], CalibrationController]

    def __init__(self) -> None:
        super().__init__()
        self.controller = self.controller_type(self.post_message)

    @override
    def get_name(self) -> str:
        """Return the stable capability name used by the plugin manager and search."""
        return self.name

    @override
    def get_ui(self) -> str:
        return self.controller.get_ui()

    @override
    def on_message(self, message: Any) -> None:
        self.controller.on_message(message)

    @override
    def on_lifecycle_event(self, event: Any, context: Any) -> None:
        self.controller.on_lifecycle_event(event, context)

    @override
    def on_unload(self) -> None:
        self.controller.disconnect()
