"""Describe the fields and defaults of the volumetric-flow test."""

from ..common.forms import Field, field_schema as serialize_fields, resolve_fields as resolve_calibration_fields
from .domain.calibration import Settings
from .domain.errors import CalibrationError
from .domain.geometry import Bed
from .gcode.firmware import FIRMWARES


FIELDS = (
    Field("firmware", "printer", "choice", choices=tuple(FIRMWARES), default="klipper"),
    # A square bed is only a fallback: the profile normally supplies its polygon.
    Field("bed_polygon", "printer", "polygon",
          default=((0.0, 0.0), (220.0, 0.0), (220.0, 220.0), (0.0, 220.0))),
    Field("bed_exclusions", "printer", "polygons", default=()),
    Field("nozzle_diameter_mm", "printer", "number", "mm", 0.1, 2, 0.4),
    Field("z_offset_mm", "printer", "number", "mm", -0.5, 0.5, 0),
    Field("travel_speed_mm_s", "printer", "number", "mm/s", 5, 1000, 200),
    Field("acceleration_mm_s2", "printer", "number", "mm/s²", 1, 100000, 5000),
    Field("relative_extrusion", "printer", "boolean", default=True),
    Field("firmware_retraction", "printer", "boolean", default=False),
    Field("klipper_object_definition", "printer", "boolean", default=False),
    Field("filament_diameter_mm", "filament", "number", "mm", 1, 4, 1.75),
    Field("nozzle_temperature_c", "filament", "integer", "°C", 100, 500, 220),
    Field("bed_temperature_c", "filament", "integer", "°C", 0, 150, 60),
    Field("chamber_temperature_c", "filament", "integer", "°C", 0, 150, 0),
    Field("retract_length_mm", "filament", "number", "mm", 0, 30, 1),
    Field("retract_speed_mm_s", "filament", "number", "mm/s", 1, 300, 35),
    Field("deretract_speed_mm_s", "filament", "number", "mm/s", 1, 300, 0, allow_zero=True),
    Field("start_flow_mm3_s", "test", "number", "mm³/s", 1, 50, 5),
    Field("end_flow_mm3_s", "test", "number", "mm³/s", 1, 200, 25),
    Field("flow_step_mm3_s", "test", "number", "mm³/s", 0.01, 10, 2),
    Field("filament_per_sample_mm", "test", "number", "mm", 50, 5000, 200),
    Field("print_speed_mm_s", "test", "number", "mm/s", 5, 500, 20),
)
"""The ordered form schema used by the browser and Python.

Only the «test» group is shown in the wizard; every other value comes from
the merged print profile, and its default here is the last resort when the
profile does not carry the key at all.
"""

FIELDS_BY_KEY = {field.key: field for field in FIELDS}
"""Stable field IDs accepted in draft edit messages."""



def field_schema() -> list[dict[str, object]]:
    """Serialize the Max Flowrate form schema for the WebView."""
    return serialize_fields(FIELDS)


def resolve_fields(orca_values: dict[str, tuple[object, str]],
                   overrides: dict[str, object]) -> tuple[dict[str, object], list[CalibrationError]]:
    """Apply manual values, Orca profile settings and Max Flowrate defaults."""
    return resolve_calibration_fields(FIELDS, orca_values, overrides)


def settings_and_bed(values: dict[str, object], snapshot) -> tuple[Settings, Bed, bool]:
    """Convert validated values to machine settings, a bed, and the Klipper mesh flag.

    The machine start and end G-code are not form fields: they come straight
    from the printer profile, so the form cannot drift away from the slicer.
    """
    options = dict(values)
    bed = Bed(options.pop("bed_polygon"), options.pop("bed_exclusions"))
    klipper_object_definition = options.pop("klipper_object_definition")
    options["start_gcode"] = str((snapshot.values.get("start_gcode") or ("", ""))[0])
    options["end_gcode"] = str((snapshot.values.get("end_gcode") or ("", ""))[0])
    return Settings(**options), bed, klipper_object_definition
