"""List the calibrators bundled with the collection and their UI entry points."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from .accuracy.ui.controller import VIEW as ACCURACY_VIEW
from .accuracy.ui.controller import AccuracyController
from .common.assets import CalculatorView
from .max_flowrate.ui.controller import VIEW as MAX_FLOWRATE_VIEW
from .max_flowrate.ui.controller import MaxFlowrateController
from .pressure_advance.ui.controller import VIEW as PRESSURE_ADVANCE_VIEW
from .pressure_advance.ui.controller import PressureAdvanceController
from .retraction.ui.controller import VIEW as RETRACTION_VIEW
from .retraction.ui.controller import RetractionController


class PageController(Protocol):
    """The operations the catalog needs from an embedded calibrator."""

    def on_message(self, message: Any) -> None:
        """Handle a WebView message while the Orca Pages callback is active."""


@dataclass(frozen=True)
class Calibrator:
    """A routable calculator, keyed independently of its translated label."""

    key: str
    """Stable value sent by the WebView when selecting a calibrator."""

    name: str
    """Stable title of the calibrator's dedicated Orca tab."""

    controller: Callable[[Callable[[dict[str, Any]], None]], PageController]
    """Constructs a controller with a callable that replies to its own view."""

    view: CalculatorView
    """Reusable markup, styles and mount function for both entry points."""

    in_development: bool = False
    """Whether the catalog shows a placeholder status alongside the entry."""


MAX_FLOWRATE = Calibrator(
    "max-flowrate",
    "K3D Max Flowrate",
    MaxFlowrateController,
    MAX_FLOWRATE_VIEW,
)
"""The volumetric-flow calculator and its printable G-code generator."""

PRESSURE_ADVANCE = Calibrator(
    "pressure-advance",
    "K3D Pressure Advance",
    PressureAdvanceController,
    PRESSURE_ADVANCE_VIEW,
)
"""The Pressure Advance tower calculator and its additional calibration goals."""

RETRACTION = Calibrator("retraction", "K3D Retraction", RetractionController, RETRACTION_VIEW)
"""The two-tower sweep of retraction length and speed."""

ACCURACY = Calibrator("accuracy", "K3D Accuracy", AccuracyController, ACCURACY_VIEW)
"""The K3D v8 dimensional calibration and project compensation workflow."""

CALIBRATORS = {
    calibrator.key: calibrator
    for calibrator in (PRESSURE_ADVANCE, RETRACTION, MAX_FLOWRATE, ACCURACY)
}
"""Catalog order and route lookup, using the same stable keys."""

VISIBLE_KEYS = (PRESSURE_ADVANCE.key, RETRACTION.key, MAX_FLOWRATE.key)
"""Calibrators shown in the catalog; the others stay bundled and hidden for now."""
