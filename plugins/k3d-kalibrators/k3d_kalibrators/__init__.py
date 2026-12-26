"""Register the K3D collection as the plugin's only Orca page."""

import orca

from .common.compat import override
from .max_flowrate.pipeline import MaxFlowratePipeline
from .ui.router import CalibratorsPage


@orca.plugin
class K3DKalibratorsPlugin(orca.base):
    """Orca entry point for the catalog and the K3D calibrators.

    The wheel exposes a single page: every calibrator is a tab inside
    «K3D Kalibrators» instead of a separate Orca tab. The slicing capability
    is not a tab: it completes an exported plate with the calibrator's body.
    """

    @override
    def register_capabilities(self) -> None:
        """Register the collection page and the Max Flowrate slicing step.

        No permissions are declared up front: the slicing step asks Orca for the
        `tools` permission on its first use, and without it the calibrator falls
        back to the standalone file. Declaring it here would have made a denied
        prompt abort the plugin load.
        """
        orca.register_capability(CalibratorsPage)
        orca.register_capability(MaxFlowratePipeline)
