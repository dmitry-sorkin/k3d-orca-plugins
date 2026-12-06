"""Describe retraction test fields, defaults, and Orca override validation."""

from ..common.firmware import FIRMWARES
from ..common.forms import Field
from ..common.geometry import Bed
from .domain.calibration import Settings


FIELDS = (
    Field("firmware", "printer", "choice", choices=tuple(FIRMWARES)),
    Field("bed_polygon", "printer", "polygon"),
    Field("bed_exclusions", "printer", "polygons", default=()),
    Field("printable_height_mm", "printer", "number", "mm", 0, 10000, 0),
    Field("z_offset_mm", "printer", "number", "mm", -1.5, 1.5, 0),
    Field("travel_speed_mm_s", "printer", "number", "mm/s", 10, 1000, 150),
    Field("relative_extrusion", "printer", "boolean", default=False),
    Field("filament_diameter_mm", "filament", "number", "mm", 0.1, 5, 1.75),
    Field("nozzle_temperature_c", "filament", "integer", "°C", 100, 500),
    Field("bed_temperature_c", "filament", "integer", "°C", 0, 150),
    Field("chamber_temperature_c", "filament", "integer", "°C", 0, 150, 0),
    Field("fan_percent", "filament", "integer", "%", 0, 100, 100),
    Field("flow_percent", "filament", "number", "%", 1, 200, 100),
    Field("apply_pressure_advance", "filament", "boolean", default=False),
    Field("pressure_advance", "filament", "number", "", 0, 2, 0,
          when=(("apply_pressure_advance", (True,)),)),
    Field("retract_length_bottom_mm", "test", "number", "mm", 0, 20, 1.0),
    Field("retract_length_top_mm", "test", "number", "mm", 0, 20, 0.2),
    Field("retract_speed_bottom_mm_s", "test", "number", "mm/s", 5, 150, 30),
    Field("retract_speed_top_mm_s", "test", "number", "mm/s", 5, 150, 30),
    Field("segment_count", "test", "integer", "", 2, 100, 10),
    Field("segment_height_mm", "test", "number", "mm", 0.5, 20, 3),
    Field("tower_spacing_mm", "test", "number", "mm", 40, 10000, 100),
    Field("hard_mode", "test", "boolean", default=False),
    Field("layer_height_mm", "advanced", "number", "mm", 0.05, 1.5, 0.25),
    Field("outer_wall_line_width_mm", "advanced", "number", "mm", 0.1, 2, 0.4),
    Field("first_layer_line_width_mm", "advanced", "number", "mm", 0.1, 2, 0.6),
    Field("print_speed_mm_s", "advanced", "number", "mm/s", 10, 1000, 60),
    Field("first_layer_speed_mm_s", "advanced", "number", "mm/s", 10, 1000, 30),
    Field("acceleration_mm_s2", "advanced", "number", "mm/s²", 0, 50000, 0),
    Field("start_gcode", "machine_code", "code"),
    Field("end_gcode", "machine_code", "code"),
)
"""Stable field IDs grouped by test, profile and machine G-code."""


def settings_and_bed(values: dict[str, object]) -> tuple[Settings, Bed]:
    """Separate validated placement inputs and resolve the optional fixed PA."""
    options = dict(values)
    bed = Bed(options.pop("bed_polygon"), options.pop("bed_exclusions"))
    if not options.pop("apply_pressure_advance"):
        options["pressure_advance"] = None
    return Settings(**options), bed
