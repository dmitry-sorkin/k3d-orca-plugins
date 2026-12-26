"""Firmware-specific preparatory commands and retract/recover operations."""

from .compat import override
from .geometry import Rectangle

PRESSURE_ADVANCE_DECIMAL_PLACES = 6


def pressure_advance_value(coefficient: float) -> str:
    """Encode a PA coefficient without dropping digits or using scientific notation."""
    return f"{coefficient:.{PRESSURE_ADVANCE_DECIMAL_PLACES}f}".rstrip("0").rstrip(".")


class Firmware:
    """Command hooks for Cartesian printer firmware.

    Subclasses supply the commands specific to each firmware. Motion setup
    and retract/recover use defaults shared by the supported dialects.
    """

    part_cooling_off = "M107"
    """Command to stop part cooling before the first layer."""

    def object_definition(self, name: str, area: Rectangle) -> tuple[str, ...]:  # noqa: ARG002 - preserve the callback signature and keyword names
        """Return optional object metadata before the machine's start G-code."""
        return ()

    def prepare_motion(
        self,
        acceleration_mm_s2: float,
        flow_percent: float = 100,
    ) -> tuple[str, ...]:
        """Initialize cooling and overrides. A zero acceleration keeps the start setting."""
        acceleration = (
            (f"M204 S{acceleration_mm_s2:g} ; Set test acceleration in mm/s^2",)
            if acceleration_mm_s2
            else ()
        )
        return (
            f"{self.part_cooling_off} ; Turn off part cooling for the calibration",
            *acceleration,
            "M220 S100 ; Reset the firmware feedrate multiplier",
            f"M221 S{flow_percent:g} ; "
            + (
                "Reset the firmware extrusion multiplier"
                if flow_percent == 100
                else "Set the firmware extrusion multiplier"
            ),
        )

    def pressure_advance(self, coefficient: float) -> str:
        """Format the command for the extruder selected by the start sequence."""
        raise NotImplementedError

    def retract(self, retracting: bool) -> str:
        """Emit the firmware-managed G10 retract or G11 recovery command."""
        return "G10 ; Firmware retract" if retracting else "G11 ; Firmware recover"


class Marlin(Firmware):
    """Marlin's Linear Advance uses M900 with a K coefficient."""

    @override
    def pressure_advance(self, coefficient: float) -> str:
        """Set Linear Advance on the active extruder."""
        return f"M900 K{pressure_advance_value(coefficient)}"


class RepRapFirmware(Firmware):
    """Use RRF's pressure advance setting for drive zero."""

    @override
    def pressure_advance(self, coefficient: float) -> str:
        """Set PA for drive D0. The PA controller requires the default tool."""
        return f"M572 D0 S{pressure_advance_value(coefficient)}"


class Klipper(Firmware):
    """Support Klipper PA, smoothing and optional adaptive mesh metadata."""

    @override
    def pressure_advance(self, coefficient: float) -> str:
        """Set Klipper PA on the active extruder."""
        return f"SET_PRESSURE_ADVANCE ADVANCE={pressure_advance_value(coefficient)}"

    def smooth_time(self, seconds: float) -> str:
        """Set Klipper's pressure advance smoothing window in seconds."""
        return f"SET_PRESSURE_ADVANCE SMOOTH_TIME={seconds:g}"

    @override
    def object_definition(self, name: str, area: Rectangle) -> tuple[str, ...]:
        """Declare the actual print envelope when the user opts in to adaptive mesh."""
        corners = area.corners()
        polygon = ",".join(f"[{x:.3f},{y:.3f}]" for x, y in (*corners, corners[0]))
        center_x = (area.min_x + area.max_x) / 2
        center_y = (area.min_y + area.max_y) / 2
        return (
            f"EXCLUDE_OBJECT_DEFINE NAME={name} CENTER={center_x:.3f},{center_y:.3f} POLYGON=[{polygon}]",
        )


FIRMWARES = {"marlin": Marlin(), "klipper": Klipper(), "rrf": RepRapFirmware()}
"""Supported form IDs and their stateless command adapters."""

ORCA_FIRMWARE_IDS = {
    "marlin": "marlin",
    "marlin2": "marlin",
    "klipper": "klipper",
    "reprapfirmware": "rrf",
}
"""Map Orca gcode_flavor values to the form's stable adapter IDs."""
