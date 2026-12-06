"""Registration for the standalone Max Flowrate wheel."""

import orca

from .max_flowrate.ui.page import MaxFlowratePage


@orca.plugin
class K3DMaxFlowratePlugin(orca.base):
    """Register a single Max Flowrate tab when using the standalone wheel."""

    def register_capabilities(self) -> None:
        """Register the same page class and stable name as the collection."""
        orca.register_capability(MaxFlowratePage)
