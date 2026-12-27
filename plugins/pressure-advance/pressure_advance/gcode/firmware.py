"""Pressure Advance adapters for the slicer-managed tower."""

from ...common.compat import override
from ...common.firmware import FIRMWARES, Firmware, pressure_advance_value


class Bambu(Firmware):
    """Use Bambu Lab fan control and Orca's linear pressure advance model."""

    part_cooling_off = "M106 S0"

    @override
    def pressure_advance(self, coefficient: float) -> str:
        """Select the linear model with each K value, as Orca's GCodeWriter does."""
        return f"M900 K{pressure_advance_value(coefficient)} L1000 M10"


PA_FIRMWARES = {**FIRMWARES, "bambu": Bambu()}
"""Only the PA tower implements the Bambu commands."""
