"""Expose the Max Flowrate controller as a dedicated Orca Pages capability."""

from ...common.compat import override
from typing import Any

import orca

from .controller import MaxFlowrateController


class MaxFlowratePage(orca.pages.PagesPluginCapabilityBase):
    """Mount the controller as a tab and forward Orca's native callbacks."""

    def __init__(self) -> None:
        super().__init__()
        self.controller = MaxFlowrateController(self.post_message)

    @override
    def get_name(self) -> str:
        """Return the stable capability name used by the plugin manager and search."""
        return "K3D Max Flowrate"

    @override
    def get_ui(self) -> str:
        """Return the same page the catalog mounts in its view."""
        return self.controller.get_ui()

    @override
    def on_message(self, message: Any) -> None:
        """Dispatch a browser message inside the active Orca callback context."""
        self.controller.on_message(message)

    @override
    def on_lifecycle_event(self, event: Any, context: Any) -> None:
        """Relay Orca events that may have changed the effective presets."""
        self.controller.on_lifecycle_event(event, context)

    @override
    def on_unload(self) -> None:
        """Detach this tab from shared session notifications."""
        self.controller.disconnect()
