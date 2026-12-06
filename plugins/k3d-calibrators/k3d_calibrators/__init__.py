"""Register the K3D collection and its individually switchable Orca pages."""

import orca

from .accuracy.ui.page import AccuracyPage
from .max_flowrate.ui.page import MaxFlowratePage
from .pressure_advance.ui.page import PressureAdvancePage
from .retraction.ui.page import RetractionPage
from .ui.router import CalibratorsPage


@orca.plugin
class K3DCalibratorsPlugin(orca.base):
    """Orca entry point for the catalog and the K3D calibrators."""

    def register_capabilities(self) -> None:
        """Register the Pages in tab order, retaining their stable names."""
        orca.register_capability(CalibratorsPage)
        orca.register_capability(MaxFlowratePage)
        orca.register_capability(PressureAdvancePage)
        orca.register_capability(RetractionPage)
        orca.register_capability(AccuracyPage)
