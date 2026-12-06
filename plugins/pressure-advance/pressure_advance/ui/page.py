"""Expose Pressure Advance as a dedicated Orca Pages capability."""

from typing import Any

import orca

from .controller import PressureAdvanceController


class PressureAdvancePage(orca.pages.PagesPluginCapabilityBase):
    """Own the Pressure Advance controller in Orca's top-level tab."""

    def __init__(self) -> None:
        super().__init__()
        self.controller = PressureAdvanceController(self.post_message)

    def get_name(self) -> str:
        """Return the stable capability name Orca uses in the tab and search."""
        return "K3D Pressure Advance"

    def get_ui(self) -> str:
        """Return the same component the catalog mounts in its view."""
        return self.controller.get_ui()

    def on_message(self, message: Any) -> None:
        """Forward a WebView message while the Orca callback context is active."""
        self.controller.on_message(message)

    def on_lifecycle_event(self, event: object, context: object) -> None:
        """Forward host events that may change a calibration profile."""
        self.controller.on_lifecycle_event(event, context)

    def on_unload(self) -> None:
        """Unsubscribe the tab from shared draft updates."""
        self.controller.disconnect()
