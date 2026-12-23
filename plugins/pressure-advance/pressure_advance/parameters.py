"""Form schema, defaults and conditional inputs for the PA tower."""

from decimal import Decimal, ROUND_HALF_UP

from ..common.firmware import FIRMWARES
from ..common.forms import Field
from ..common.geometry import Bed
from ..common.errors import CalibrationError
from .domain.calibration import MAX_FAST_SPEED_MM_S, MIN_SPEED_DIFFERENCE_MM_S, Goal, Settings


FIELDS = (
    Field("firmware", "printer", "choice", choices=tuple(FIRMWARES)),
    Field("bed_polygon", "printer", "polygon"),
    Field("bed_exclusions", "printer", "polygons", default=()),
    Field("printable_height_mm", "printer", "number", "mm", 0, 10000, 0),
    Field("nozzle_diameter_mm", "printer", "number", "mm", 0.1, 2),
    Field("z_offset_mm", "printer", "number", "mm", -0.5, 0.5, 0),
    Field("travel_speed_mm_s", "printer", "number", "mm/s", 5, 1000, 200),
    Field("acceleration_mm_s2", "printer", "number", "mm/s²", 500, 50000, 5000),
    Field("relative_extrusion", "printer", "boolean", default=True),
    Field("firmware_retraction", "printer", "boolean", default=False),
    Field("klipper_object_definition", "printer", "boolean", default=False, when=(("firmware", ("klipper",)),)),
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
    Field("slow_speed_mm_s", "test", "number", "mm/s", 5, 500, 30),
    Field("fast_speed_mm_s", "test", "number", "mm/s", 5, MAX_FAST_SPEED_MM_S, 100),
    Field("smooth_time_s", "test", "number", "s", 0.005, 0.2, 0.04),
    Field("goal", "test", "choice", default=Goal.NONE.value, choices=tuple(goal.value for goal in Goal)),
    Field("smooth_start_s", "test", "number", "s", 0.005, 0.2, 0.02, when=(("goal", ("smooth_time",)),)),
    Field("smooth_end_s", "test", "number", "s", 0.005, 0.2, 0.05, when=(("goal", ("smooth_time",)),)),
    Field("acceleration_start_mm_s2", "test", "number", "mm/s²", 500, 50000, 1000, when=(("goal", ("acceleration",)),)),
    Field("acceleration_end_mm_s2", "test", "number", "mm/s²", 500, 50000, 10000, when=(("goal", ("acceleration",)),)),
    Field("flow_start_mm3_s", "test", "number", "mm³/s", 1, 200, 5, when=(("goal", ("flow",)),)),
    Field("flow_end_mm3_s", "test", "number", "mm³/s", 1, 200, 20, when=(("goal", ("flow",)),)),
    Field("segment_height_mm", "advanced", "number", "mm", 1, 100, 3),
    Field("layer_height_limit_mm", "advanced", "number", "mm", 0.1, 10, 0.3),
    Field("tower_width_mm", "advanced", "number", "mm", 10, 1000, 40),
    Field("slow_line_length_mm", "advanced", "number", "mm", 0.1, 1000, 2),
    Field("min_speed_delta_mm_s", "advanced", "number", "mm/s", 0, 1000, 20),
    Field("max_speed_delta_mm_s", "advanced", "number", "mm/s", 10, 1000, 100, when=(("goal", ("flow",)),)),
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


def settings_and_bed(values: dict[str, object]) -> tuple[Settings, Bed]:
    """Build settings using only the bounds that belong to the selected goal."""
    options = dict(values)
    bed = Bed(options.pop("bed_polygon"), options.pop("bed_exclusions"))
    goal = Goal(options.pop("goal"))
    options["goal"] = goal
    if float(options["fast_speed_mm_s"]) - float(options["slow_speed_mm_s"]) < MIN_SPEED_DIFFERENCE_MM_S:
        raise CalibrationError("error.speed_difference", "slow_speed_mm_s",
                               minimum=MIN_SPEED_DIFFERENCE_MM_S)
    options["perimeter_count"] = 2
    pa_step = Decimal(str(options.pop("pa_step")))
    span = abs(Decimal(str(options["pa_end"])) - Decimal(str(options["pa_start"])))
    if span and pa_step > span:
        raise CalibrationError("error.pa_step_range", "pa_step")
    segment_count = max(2, int((span / pa_step).to_integral_value(rounding=ROUND_HALF_UP)) + 1)
    options["segment_count"] = segment_count
    options["goal_start"], options["goal_end"] = (None, None)
    for candidate, (start, end) in GOAL_FIELDS.items():
        bounds = options.pop(start), options.pop(end)
        if candidate == goal:
            options["goal_start"], options["goal_end"] = bounds
    return Settings(**options), bed
