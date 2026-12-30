"""Form schema, defaults and conditional inputs for the PA tower."""

from decimal import ROUND_HALF_UP, Decimal

from ..common.errors import CalibrationError
from ..common.forms import CalibrationInputs, Field, ValidatedFields, Values
from .domain.calibration import (
    DEFAULT_FAST_SPEED_MM_S,
    DEFAULT_FLOW_END_MM3_S,
    DEFAULT_FLOW_START_MM3_S,
    DEFAULT_LAYER_HEIGHT_LIMIT_MM,
    DEFAULT_MAX_SPEED_DELTA_MM_S,
    DEFAULT_SLOW_SPEED_MM_S,
    MAX_FAST_SPEED_MM_S,
    MIN_FLOW_MM3_S,
    MIN_SPEED_DIFFERENCE_MM_S,
    MIN_SPEED_MM_S,
    Goal,
    Settings,
)
from .gcode.firmware import PA_FIRMWARES

FIELDS = (
    Field("firmware", "printer", "choice", choices=tuple(PA_FIRMWARES)),
    Field("bed_polygon", "printer", "polygon"),
    Field("bed_exclusions", "printer", "polygons", default=()),
    Field("printable_height_mm", "printer", "number", "mm", 0, 10000, 0),
    Field("nozzle_diameter_mm", "printer", "number", "mm", 0.1, 2),
    Field("z_offset_mm", "printer", "number", "mm", -0.5, 0.5, 0),
    Field("travel_speed_mm_s", "printer", "number", "mm/s", 5, 1000, 200),
    Field("acceleration_mm_s2", "printer", "number", "mm/s²", 500, 50000, 5000),
    Field("relative_extrusion", "printer", "boolean", default=True),
    Field("firmware_retraction", "printer", "boolean", default=False),
    Field(
        "klipper_object_definition",
        "printer",
        "boolean",
        default=False,
        when=(("firmware", ("klipper",)),),
    ),
    Field("filament_diameter_mm", "filament", "number", "mm", 0.1, 5, 1.75),
    Field("nozzle_temperature_c", "filament", "integer", "°C", 100, 500),
    Field("bed_temperature_c", "filament", "integer", "°C", 0, 150),
    Field("chamber_temperature_c", "filament", "integer", "°C", 0, 150, 0),
    Field("retract_length_mm", "filament", "number", "mm", 0, 30, 1),
    Field("retract_speed_mm_s", "filament", "number", "mm/s", 1, 300, 35),
    Field("deretract_speed_mm_s", "filament", "number", "mm/s", 1, 300, 0, allow_zero=True),
    Field("fan_percent", "filament", "integer", "%", 0, 100, 100),
    Field("flow_percent", "filament", "number", "%", 1, 200, 100),
    Field("pa_start", "test", "number", "", 0, 2, 0),
    Field("pa_end", "test", "number", "", 0, 2, 0.1),
    Field("pa_step", "test", "number", "", 0.001, 0.2, 0.01),
    Field(
        "slow_speed_mm_s",
        "test",
        "number",
        "mm/s",
        MIN_SPEED_MM_S,
        500,
        DEFAULT_SLOW_SPEED_MM_S,
    ),
    Field(
        "fast_speed_mm_s",
        "test",
        "number",
        "mm/s",
        MIN_SPEED_MM_S,
        MAX_FAST_SPEED_MM_S,
        DEFAULT_FAST_SPEED_MM_S,
    ),
    Field("smooth_time_s", "test", "number", "s", 0.005, 0.2, 0.04),
    Field(
        "goal",
        "test",
        "choice",
        default=Goal.NONE.value,
        choices=tuple(goal.value for goal in Goal),
    ),
    Field(
        "smooth_start_s",
        "test",
        "number",
        "s",
        0.005,
        0.2,
        0.02,
        when=(("goal", ("smooth_time",)),),
    ),
    Field(
        "smooth_end_s",
        "test",
        "number",
        "s",
        0.005,
        0.2,
        0.05,
        when=(("goal", ("smooth_time",)),),
    ),
    Field(
        "acceleration_start_mm_s2",
        "test",
        "number",
        "mm/s²",
        500,
        50000,
        1000,
        when=(("goal", ("acceleration",)),),
    ),
    Field(
        "acceleration_end_mm_s2",
        "test",
        "number",
        "mm/s²",
        500,
        50000,
        10000,
        when=(("goal", ("acceleration",)),),
    ),
    Field(
        "flow_start_mm3_s",
        "test",
        "number",
        "mm³/s",
        MIN_FLOW_MM3_S,
        200,
        DEFAULT_FLOW_START_MM3_S,
        when=(("goal", ("flow",)),),
    ),
    Field(
        "flow_end_mm3_s",
        "test",
        "number",
        "mm³/s",
        MIN_FLOW_MM3_S,
        200,
        DEFAULT_FLOW_END_MM3_S,
        when=(("goal", ("flow",)),),
    ),
    Field("segment_height_mm", "advanced", "number", "mm", 1, 100, 3),
    Field(
        "layer_height_limit_mm",
        "advanced",
        "number",
        "mm",
        0.1,
        10,
        DEFAULT_LAYER_HEIGHT_LIMIT_MM,
    ),
    Field("tower_width_mm", "advanced", "number", "mm", 10, 1000, 40),
    Field("slow_line_length_mm", "advanced", "number", "mm", 0.1, 1000, 2),
    Field("perimeter_count", "advanced", "integer", "", 1, 10, 2),
    Field("min_speed_delta_mm_s", "advanced", "number", "mm/s", 0, 1000, 20),
    Field(
        "max_speed_delta_mm_s",
        "advanced",
        "number",
        "mm/s",
        10,
        1000,
        DEFAULT_MAX_SPEED_DELTA_MM_S,
        when=(("goal", ("flow",)),),
    ),
    Field("start_gcode", "machine_code", "code"),
    Field("end_gcode", "machine_code", "code"),
)
"""Ordered inputs. Dependencies used by conditional fields appear first."""

GOAL_FIELDS = {
    Goal.SMOOTH_TIME: ("smooth_start_s", "smooth_end_s"),
    Goal.ACCELERATION: ("acceleration_start_mm_s2", "acceleration_end_mm_s2"),
    Goal.FLOW: ("flow_start_mm3_s", "flow_end_mm3_s"),
}
"""Map each experiment to its own bounds and units."""


def settings_and_bed(values: Values) -> CalibrationInputs[Settings]:
    fields = ValidatedFields(values)
    goal = Goal(fields.get("goal", str))
    if (
        fields.get("fast_speed_mm_s", float) - fields.get("slow_speed_mm_s", float)
        < MIN_SPEED_DIFFERENCE_MM_S
    ):
        raise CalibrationError(
            "error.speed_difference",
            "slow_speed_mm_s",
            minimum=MIN_SPEED_DIFFERENCE_MM_S,
        )
    pa_step = Decimal(str(values["pa_step"]))
    span = abs(Decimal(str(values["pa_end"])) - Decimal(str(values["pa_start"])))
    segment_count = int((span / pa_step).to_integral_value(rounding=ROUND_HALF_UP)) + 1
    if segment_count < 3:
        raise CalibrationError("error.pa_min_segments", "pa_step")
    goal_start = goal_end = None
    if goal in GOAL_FIELDS:
        start, end = GOAL_FIELDS[goal]
        goal_start = fields.get(start, float)
        goal_end = fields.get(end, float)
    settings = Settings(
        firmware=fields.get("firmware", str),
        nozzle_diameter_mm=fields.get("nozzle_diameter_mm", float),
        z_offset_mm=fields.get("z_offset_mm", float),
        travel_speed_mm_s=fields.get("travel_speed_mm_s", float),
        relative_extrusion=fields.get("relative_extrusion", bool),
        firmware_retraction=fields.get("firmware_retraction", bool),
        klipper_object_definition=fields.get("klipper_object_definition", bool),
        printable_height_mm=fields.get("printable_height_mm", float),
        filament_diameter_mm=fields.get("filament_diameter_mm", float),
        nozzle_temperature_c=fields.get("nozzle_temperature_c", int),
        bed_temperature_c=fields.get("bed_temperature_c", int),
        chamber_temperature_c=fields.get("chamber_temperature_c", int),
        retract_length_mm=fields.get("retract_length_mm", float),
        retract_speed_mm_s=fields.get("retract_speed_mm_s", float),
        deretract_speed_mm_s=fields.get("deretract_speed_mm_s", float),
        fan_percent=fields.get("fan_percent", int),
        flow_percent=fields.get("flow_percent", float),
        pa_start=fields.get("pa_start", float),
        pa_end=fields.get("pa_end", float),
        segment_count=segment_count,
        slow_speed_mm_s=fields.get("slow_speed_mm_s", float),
        fast_speed_mm_s=fields.get("fast_speed_mm_s", float),
        acceleration_mm_s2=fields.get("acceleration_mm_s2", float),
        smooth_time_s=fields.get("smooth_time_s", float),
        perimeter_count=fields.get("perimeter_count", int),
        goal=goal,
        goal_start=goal_start,
        goal_end=goal_end,
        segment_height_mm=fields.get("segment_height_mm", float),
        layer_height_limit_mm=fields.get("layer_height_limit_mm", float),
        min_speed_delta_mm_s=fields.get("min_speed_delta_mm_s", float),
        max_speed_delta_mm_s=fields.get("max_speed_delta_mm_s", float),
        tower_width_mm=fields.get("tower_width_mm", float),
        slow_line_length_mm=fields.get("slow_line_length_mm", float),
        start_gcode=fields.get("start_gcode", str),
        end_gcode=fields.get("end_gcode", str),
    )
    return CalibrationInputs(settings, fields.bed())
