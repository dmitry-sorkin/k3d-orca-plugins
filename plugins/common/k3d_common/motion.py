"""Write G-code moves with consistent extrusion coordinates and retraction."""

from math import hypot, isfinite
from typing import Protocol

from .errors import CalibrationError
from .extrusion import Bead, filament_area_mm2
from .firmware import Firmware
from .workspace import Position, Workspace


def layer_tags(z_mm: float, layer_height_mm: float) -> tuple[str, ...]:
    """Mark physical layer Z and height for Orca Preview."""
    return "; CHANGE_LAYER", f"; Z_HEIGHT: {z_mm:.3f}", f"; LAYER_HEIGHT: {layer_height_mm:.3f}"


def select_tool_command(tool_index: int) -> str:
    """Select the calibration tool after the profile's startup commands."""
    return f"T{tool_index} ; Select the calibration tool"


def motion_setup(
    tool_index: int,
    tool_count: int,
    relative_extrusion: bool,
) -> tuple[str, ...]:
    """Establish the coordinate system expected by MotionWriter before the first move."""
    tool = (select_tool_command(tool_index),) if tool_count > 1 else ()
    return (
        *tool,
        "G21 ; Use millimeters",
        "G90 ; Absolute XYZ coordinates",
        "M83 ; Relative E coordinates" if relative_extrusion else "M82 ; Absolute E coordinates",
        "G92 E0 ; Reset the extruder coordinate",
    )


def feedrate_word(speed_mm_s: float) -> str:
    """Format a G1 F word in mm/min with the shared output precision."""
    return f"F{speed_mm_s * 60:.3f}"


def commanded_speed_mm_s(speed_mm_s: float) -> float:
    """Return the speed represented by the emitted feedrate, in mm/s."""
    return float(feedrate_word(speed_mm_s)[1:]) / 60


def _extrusion_length(
    x: float | None,
    y: float | None,
    end_x: float | None,
    end_y: float | None,
) -> float:
    if x is None or y is None or end_x is None or end_y is None:
        raise CalibrationError("error.motion_coordinate")
    return hypot(end_x - x, end_y - y)


class MotionSettings(Protocol):
    """Machine settings consumed by the shared G-code motion writer."""

    @property
    def filament_diameter_mm(self) -> float: ...
    @property
    def relative_extrusion(self) -> bool: ...


class FixedRetractionSettings(MotionSettings, Protocol):
    """Constant retract and recovery settings for the flow and PA tests."""

    @property
    def firmware_retraction(self) -> bool: ...
    @property
    def retract_length_mm(self) -> float: ...
    @property
    def retract_speed_mm_s(self) -> float: ...
    @property
    def deretract_speed_mm_s(self) -> float: ...

    """Recovery speed in mm/s. Zero inherits the effective retract speed."""


class MotionWriter:
    """Append G-code while tracking absolute XYZ and relative or absolute E.

    Construction follows the renderer's G90 and G92 E0 commands. XYZ
    starts unknown because the profile's start commands may leave the
    toolhead anywhere. Set an XY position before extruding a bead. The
    deposition factor multiplies only E on moves with a bead attached.
    """

    def __init__(
        self,
        lines: list[str],
        settings: MotionSettings,
        workspace: Workspace | None = None,
        *,
        deposition_factor: float = 1.0,
    ) -> None:
        self.lines = lines
        self.settings = settings
        self.workspace = workspace
        self.position_xyz_mm: Position = (None, None, None)
        self.commanded_xyz_mm: Position = (None, None, None)
        self.extruder_position_mm = 0.0
        self.filament_area_mm2 = filament_area_mm2(settings.filament_diameter_mm)
        self.deposition_factor = deposition_factor

    def extrusion_word(self, displacement_mm: float) -> str:
        """Format an E word for a signed filament displacement in millimeters.

        In M82 mode accumulate the displacement from G92 E0. In M83 mode
        each E word contains just the move's own displacement.
        """
        if self.settings.relative_extrusion:
            return f"E{displacement_mm:.5f}"
        self.extruder_position_mm += displacement_mm
        return f"E{self.extruder_position_mm:.5f}"

    def move(
        self,
        *,
        x: float | None = None,
        y: float | None = None,
        z: float | None = None,
        speed_mm_s: float,
        bead: Bead | None = None,
    ) -> None:
        """Append a G1 move using absolute millimeters and convert speed for G1 F.

        Omitted axes keep their previous positions. Supplying a bead makes
        the XY move extrude a matching volume of raw filament. Consecutive
        coordinates that round to the same output position are omitted.
        """
        target = (x, y, z)
        previous = self.position_xyz_mm
        formatted = tuple(None if value is None else f"{value:.3f}" for value in target)
        last_command = self.commanded_xyz_mm
        cx, cy, cz = (
            old if value is None else float(value)
            for old, value in zip(last_command, formatted, strict=True)
        )
        commanded = (cx, cy, cz)
        if any(value is not None and not isfinite(value) for value in commanded):
            raise CalibrationError("error.motion_coordinate")
        if commanded[2] is not None and commanded[2] <= 0:
            raise CalibrationError("error.motion_zero_z", "z_offset_mm")
        coordinates = [
            axis + word
            for axis, word, new, old in zip("XYZ", formatted, commanded, last_command, strict=True)
            if word is not None and new != old
        ]
        if coordinates and self.workspace is not None:
            self.workspace.validate_move(
                last_command,
                commanded,
                bead_radius_mm=bead.width_mm / 2 if bead else 0.0,
            )
        start_x, start_y, start_z = previous
        end_x = start_x if x is None else x
        end_y = start_y if y is None else y
        if coordinates and bead is not None:
            segment_length_mm = _extrusion_length(start_x, start_y, end_x, end_y)
            feed_filament_mm = (
                segment_length_mm * bead.area_mm2 * self.deposition_factor / self.filament_area_mm2
            )
            coordinates.append(self.extrusion_word(feed_filament_mm))
        self.commanded_xyz_mm = commanded
        self.position_xyz_mm = (end_x, end_y, start_z if z is None else z)
        if not coordinates:
            return
        # G1 F is expressed in mm/min; all speeds in the plan are mm/s.
        self.lines.append(f"G1 {' '.join(coordinates)} {feedrate_word(speed_mm_s)}")

    def move_extruder(self, displacement_mm: float, speed_mm_s: float) -> None:
        """Append an E-only move at the given mm/s, skipping zero displacement."""
        if displacement_mm:
            self.lines.append(
                f"G1 {self.extrusion_word(displacement_mm)} {feedrate_word(speed_mm_s)}",
            )


class FixedRetractionMotionWriter(MotionWriter):
    """Add firmware-managed or fixed-length retraction to an XYZ/E writer."""

    def __init__(
        self,
        lines: list[str],
        settings: FixedRetractionSettings,
        firmware: Firmware,
        workspace: Workspace | None = None,
        *,
        deposition_factor: float = 1.0,
    ) -> None:
        super().__init__(lines, settings, workspace, deposition_factor=deposition_factor)
        self.retraction_settings = settings
        self.firmware = firmware

    def retract(self, retracting: bool) -> None:
        """Run firmware-managed retraction or move the E axis directly.

        A positive recovery balances the previous negative retract. E-axis
        speeds can be set separately. A zero recovery speed follows the
        final retract speed, including any manual override.
        """
        if self.retraction_settings.firmware_retraction:
            self.lines.append(self.firmware.retract(retracting))
        else:
            displacement_mm = self.retraction_settings.retract_length_mm * (-1 if retracting else 1)
            speed_mm_s = self.retraction_settings.retract_speed_mm_s
            if not retracting and self.retraction_settings.deretract_speed_mm_s != 0:
                speed_mm_s = self.retraction_settings.deretract_speed_mm_s
            self.move_extruder(displacement_mm, speed_mm_s)
