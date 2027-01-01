"""Describe retraction test fields, defaults, and Orca override validation."""

from ..common.firmware import FIRMWARES
from ..common.forms import CalibrationInputs, Field, ValidatedFields, Values
from .domain.calibration import (
    DEFAULT_RAFT_WIDTH_MM,
    DEFAULT_TOWER_WIDTH_MM,
    Settings,
)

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
    Field(
        "pressure_advance",
        "filament",
        "number",
        "",
        0,
        2,
        0,
        when=(("apply_pressure_advance", (True,)),),
    ),
    Field("retract_length_bottom_mm", "test", "number", "mm", 0, 20, 1.0),
    Field("retract_length_top_mm", "test", "number", "mm", 0, 20, 0.2),
    Field("retract_length_step_mm", "test", "number", "mm", 0.001, 20, 0.1),
    Field("retract_speed_bottom_mm_s", "test", "number", "mm/s", 5, 150, 30),
    Field("retract_speed_top_mm_s", "test", "number", "mm/s", 5, 150, 30),
    Field("retract_speed_step_mm_s", "test", "number", "mm/s", 0.001, 150, 5),
    Field("tower_spacing_mm", "test", "number", "mm", 40, 10000, 100),
    Field("hard_mode", "test", "boolean", default=False),
    Field("tower_width_mm", "advanced", "number", "mm", 5, 1000, DEFAULT_TOWER_WIDTH_MM),
    Field("raft_width_mm", "advanced", "number", "mm", 5, 1000, DEFAULT_RAFT_WIDTH_MM),
    Field("segment_height_mm", "advanced", "number", "mm", 0.5, 20, 3),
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


def settings_and_bed(values: Values) -> CalibrationInputs[Settings]:
    fields = ValidatedFields(values)
    settings = Settings(
        firmware=fields.get("firmware", str),
        printable_height_mm=fields.get("printable_height_mm", float),
        relative_extrusion=fields.get("relative_extrusion", bool),
        z_offset_mm=fields.get("z_offset_mm", float),
        travel_speed_mm_s=fields.get("travel_speed_mm_s", float),
        filament_diameter_mm=fields.get("filament_diameter_mm", float),
        nozzle_temperature_c=fields.get("nozzle_temperature_c", int),
        bed_temperature_c=fields.get("bed_temperature_c", int),
        chamber_temperature_c=fields.get("chamber_temperature_c", int),
        fan_percent=fields.get("fan_percent", int),
        flow_percent=fields.get("flow_percent", float),
        layer_height_mm=fields.get("layer_height_mm", float),
        outer_wall_line_width_mm=fields.get("outer_wall_line_width_mm", float),
        first_layer_line_width_mm=fields.get("first_layer_line_width_mm", float),
        print_speed_mm_s=fields.get("print_speed_mm_s", float),
        first_layer_speed_mm_s=fields.get("first_layer_speed_mm_s", float),
        acceleration_mm_s2=fields.get("acceleration_mm_s2", float),
        pressure_advance=fields.get("pressure_advance", float)
        if fields.get("apply_pressure_advance", bool)
        else None,
        retract_length_bottom_mm=fields.get("retract_length_bottom_mm", float),
        retract_length_top_mm=fields.get("retract_length_top_mm", float),
        retract_length_step_mm=fields.get("retract_length_step_mm", float),
        retract_speed_bottom_mm_s=fields.get("retract_speed_bottom_mm_s", float),
        retract_speed_top_mm_s=fields.get("retract_speed_top_mm_s", float),
        retract_speed_step_mm_s=fields.get("retract_speed_step_mm_s", float),
        segment_height_mm=fields.get("segment_height_mm", float),
        tower_spacing_mm=fields.get("tower_spacing_mm", float),
        tower_width_mm=fields.get("tower_width_mm", float),
        raft_width_mm=fields.get("raft_width_mm", float),
        hard_mode=fields.get("hard_mode", bool),
        start_gcode=fields.get("start_gcode", str),
        end_gcode=fields.get("end_gcode", str),
    )
    return CalibrationInputs(settings, fields.bed())
