"""Expose the dimensional accuracy workflow as a dedicated Orca Pages capability."""

from typing import Any

import orca

from ...common.compat import override
from .controller import AccuracyController
from .notifications import ACCURACY_NOTIFICATIONS


class AccuracyPage(orca.pages.PagesPluginCapabilityBase):
    """Mount the same calculator as the catalog and forward native events."""

    def __init__(self) -> None:
        super().__init__()
        self.controller = AccuracyController(self.post_message)

    @override
    def get_name(self) -> str:
        """Return the stable tab and search name."""
        return "K3D Accuracy"

    @override
    def get_ui(self) -> str:
        """Return the exact form used by the K3D catalog."""
        return self.controller.get_ui()

    @override
    def on_message(self, message: Any) -> None:
        """Forward form commands in Orca's audited Pages callback."""
        if isinstance(message, dict):
            ACCURACY_NOTIFICATIONS.remember_locale(message.get("webview_locale"))
        self.controller.on_message(message)

    @override
    def on_lifecycle_event(self, event: Any, context: Any) -> None:  # noqa: ARG002 - preserve the callback signature and keyword names
        """Check corrections when the dedicated tab is enabled in Orca."""
        ACCURACY_NOTIFICATIONS.on_lifecycle_event(event)
