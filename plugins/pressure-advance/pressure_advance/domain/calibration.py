"""Plan the geometry and measurements of a K3D v2.8 Pressure Advance tower.

The tower changes PA along Z. The four faces, in clockwise printing order
from the rear, can vary smoothing time, acceleration or volumetric flow.
The plan records the settings actually sent to the firmware after rounding.
"""

from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from enum import Enum
from math import ceil, floor, inf, sqrt

from ...common.errors import CalibrationError
from ...common.extrusion import Bead
from ...common.firmware import PRESSURE_ADVANCE_DECIMAL_PLACES
from ...common.geometry import Bed, Point, Rectangle, bounds
from ...common.jobs import require_tower_budget
from ...common.motion import commanded_speed_mm_s
from ...common.paths import Infill, diagonal_zigzag


class Goal(str, Enum):
    """Optional experimental variable held constant on each face."""

    NONE = "none"
    SMOOTH_TIME = "smooth_time"
    ACCELERATION = "acceleration"
    FLOW = "flow"


FACE_DIRECTIONS = (("rear", (1, 0)), ("right", (0, -1)), ("front", (-1, 0)), ("left", (0, 1)))
"""Face order on the table and in the clockwise G-code."""

MAX_SEPARATOR_OFFSET_MM = 0.2
"""Limit the visible segment marker to the K3D wall offset."""

MAX_FAST_SPEED_MM_S = 1000
"""Upper bound for explicit and flow-derived fast moves."""

MIN_SPEED_MM_S = 5
DEFAULT_FAST_SPEED_MM_S = 100
DEFAULT_SLOW_SPEED_MM_S = 30
DEFAULT_MAX_SPEED_DELTA_MM_S = 100
DEFAULT_LAYER_HEIGHT_LIMIT_MM = 0.3
DEFAULT_FLOW_START_MM3_S = 5
DEFAULT_FLOW_END_MM3_S = 20
MIN_FLOW_MM3_S = 1

MIN_SPEED_DIFFERENCE_MM_S = 20
"""Minimum gap between the slow and fast speeds in the test."""


@dataclass(frozen=True)
class Settings:
    """Validated profile inputs and experimental settings for a single tower.

    All dimensions refer to physical millimeters and feed rates use mm/s.
    The flow multiplier is a percentage of the nominal material deposition. Goal bounds use
    seconds, mm/s² or mm³/s according to the selected goal. A printable
    height of zero means Orca did not provide a Z limit.
    """

    firmware: str
    nozzle_diameter_mm: float
    z_offset_mm: float
    travel_speed_mm_s: float
    relative_extrusion: bool
    firmware_retraction: bool
    klipper_object_definition: bool
    printable_height_mm: float
    filament_diameter_mm: float
    nozzle_temperature_c: int
    bed_temperature_c: int
    chamber_temperature_c: int
    retract_length_mm: float
    retract_speed_mm_s: float
    deretract_speed_mm_s: float
    fan_percent: int
    flow_percent: float
    pa_start: float
    pa_end: float
    pa_step: float
    slow_speed_mm_s: float
    fast_speed_mm_s: float
    acceleration_mm_s2: float
    smooth_time_s: float
    perimeter_count: int
    goal: Goal
    goal_start: float | None
    goal_end: float | None
    segment_height_mm: float
    layer_height_limit_mm: float
    min_speed_delta_mm_s: float
    max_speed_delta_mm_s: float
    tower_width_mm: float
    slow_line_length_mm: float
    start_gcode: str
    end_gcode: str


@dataclass(frozen=True)
class Segment:
    """A PA value and the commanded Z at its first tower layer."""

    number: int
    coefficient: float
    first_z_mm: float


@dataclass(frozen=True)
class Face:
    """One wall's motion and optional firmware setting."""

    name: str
    direction: tuple[int, int]
    slow_speed_mm_s: float
    fast_speed_mm_s: float
    slow_length_mm: float
    goal_value: float
    commanded_flow_mm3_s: float
    reachable_speed_mm_s: float
    """Optimistic peak on the shortest fast portion using the profile limits."""


@dataclass(frozen=True)
class Plan:
    """Placed tower, measured values, and the first-layer paths.

    Purge and raft points are in absolute printer XY. Layer indices count
    the raft as layer zero, matching the K3D tower's segment numbering.
    The envelope encloses extruded beads including the purge path.
    """

    center: Point
    envelope: Rectangle
    tower_width_mm: float
    layer_height_mm: float
    wall_width_mm: float
    purge_line_width_mm: float
    raft_line_width_mm: float
    purge_path: tuple[Point, ...]
    raft_outline: tuple[Point, ...]
    raft_fill: tuple[Point, ...]
    layers_per_segment: int
    segments: tuple[Segment, ...]
    faces: tuple[Face, ...]
    speed_delta_low: bool


def rounded(value: float, places: int = 0) -> float:
    """Round positive K3D dimensions and control values half away from zero."""
    return float(Decimal(str(value)).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP))


def steps(lower: float, upper: float, count: int, places: int) -> tuple[float, ...]:
    """Interpolate an inclusive ascending series without accumulating error."""
    start, end = sorted((Decimal(str(lower)), Decimal(str(upper))))
    precision = Decimal(1).scaleb(-places)
    return tuple(
        float(
            (start + (end - start) * index / (count - 1)).quantize(
                precision,
                rounding=ROUND_HALF_UP,
            ),
        )
        for index in range(count)
    )


def sweep_segment_count(lower: float, upper: float, step: float) -> int:
    """Return the number of exact step values plus a separate top endpoint."""
    span = abs(Decimal(str(upper)) - Decimal(str(lower)))
    increment = Decimal(str(step))
    if increment <= 0:
        raise ValueError("The PA step must be positive.")
    if not span:
        return 1
    return int((span / increment).to_integral_value(rounding=ROUND_CEILING)) + 1


def stepped_values(
    lower: float,
    upper: float,
    step: float,
    count: int,
    places: int,
) -> tuple[float, ...]:
    """Advance by the exact step and use the endpoint as the last value if needed."""
    start = Decimal(str(lower))
    end = Decimal(str(upper))
    increment = abs(Decimal(str(step)))
    direction = 1 if end >= start else -1
    precision = Decimal(1).scaleb(-places)
    values = (
        end if index == count - 1 else start + direction * increment * index
        for index in range(count)
    )
    return tuple(float(value.quantize(precision, rounding=ROUND_HALF_UP)) for value in values)


def raft_path(center: Point, raft_size_mm: float, nominal_width_mm: float) -> Infill:
    """Return the PA raft path and line width, leaving room for its outline."""
    try:
        return diagonal_zigzag(center, raft_size_mm - nominal_width_mm * 1.5, nominal_width_mm)
    except ValueError as error:
        raise CalibrationError("error.tower_width", "tower_width_mm") from error


def wall_bead(
    nozzle_diameter_mm: float,
    layer_height_limit_mm: float,
    goal: Goal,
    speed_mm_s: float,
) -> Bead:
    """Use the same rounded wall dimensions for flow suggestions and the tower."""
    width_scale, height_scale = (1.5, 0.75) if goal == Goal.FLOW else (1.05, 0.5)
    width_mm = rounded(nozzle_diameter_mm * width_scale, 2)
    height_mm = min(layer_height_limit_mm, rounded(nozzle_diameter_mm * height_scale, 2))
    return Bead(width_mm, height_mm, speed_mm_s)


def flow_start_for_speed_difference(
    extrusion_area_mm2: float,
    slow_speed_mm_s: float,
    max_speed_delta_mm_s: float,
    minimum_speed_delta_mm_s: float,
) -> float:
    """Return the smallest initial flow giving every face the required speed gap."""

    def difference(flow_mm3_s: float) -> float:
        fast = commanded_speed_mm_s(flow_mm3_s / extrusion_area_mm2)
        slow = commanded_speed_mm_s(max(slow_speed_mm_s, fast - max_speed_delta_mm_s))
        return fast - slow

    low, high = 0.0, 200.0
    for _ in range(60):
        mid = (low + high) / 2
        if difference(mid) >= minimum_speed_delta_mm_s:
            high = mid
        else:
            low = mid
    return ceil(high * 10) / 10


@dataclass(frozen=True)
class TowerDefaults:
    """Automatic PA speeds and flow bounds based on the selected material."""

    slow_mm_s: int
    fast_mm_s: int
    start_mm3_s: float
    end_mm3_s: float


def tower_defaults(nozzle_mm: float, ratio: float, flow_limit_mm3_s: float | None) -> TowerDefaults:
    """Keep automatic speeds within the material budget for both wall geometries.

    The flow test needs space for four faces at the planner's 0.1 mm³/s
    suggestion precision. Reduce the slow speed only when the default would
    leave too little room for the required speed change. The normal planner
    still validates the final bounds and any edits.
    """
    wall = wall_bead(nozzle_mm, DEFAULT_LAYER_HEIGHT_LIMIT_MM, Goal.NONE, DEFAULT_FAST_SPEED_MM_S)
    flow = wall_bead(nozzle_mm, DEFAULT_LAYER_HEIGHT_LIMIT_MM, Goal.FLOW, DEFAULT_SLOW_SPEED_MM_S)
    area = flow.area_mm2 * ratio
    end = min(DEFAULT_FLOW_END_MM3_S, flow_limit_mm3_s or DEFAULT_FLOW_END_MM3_S)
    span = (len(FACE_DIRECTIONS) - 1) / 10
    slow_limit = floor((end - span) / area) - MIN_SPEED_DIFFERENCE_MM_S
    slow = max(MIN_SPEED_MM_S, min(DEFAULT_SLOW_SPEED_MM_S, slow_limit))
    fast = DEFAULT_FAST_SPEED_MM_S
    if flow_limit_mm3_s:
        fast = min(fast, floor(flow_limit_mm3_s / (wall.area_mm2 * ratio)))
    minimum = flow_start_for_speed_difference(
        area,
        slow,
        DEFAULT_MAX_SPEED_DELTA_MM_S,
        MIN_SPEED_DIFFERENCE_MM_S,
    )
    start = max(minimum, min(DEFAULT_FLOW_START_MM3_S, end - span))
    return TowerDefaults(slow, fast, max(MIN_FLOW_MM3_S, min(start, end)), end)


def _face_values(settings: Settings) -> tuple[float, ...]:
    if settings.goal == Goal.NONE:
        secondary = (0.0,) * 4
    else:
        precision = {
            Goal.ACCELERATION: 0,
            Goal.SMOOTH_TIME: PRESSURE_ADVANCE_DECIMAL_PLACES,
            Goal.FLOW: 3,
        }[settings.goal]
        if settings.goal_start is None or settings.goal_end is None:
            raise CalibrationError("error.required", "goal")
        secondary = steps(settings.goal_start, settings.goal_end, 4, precision)
        if settings.goal_start != settings.goal_end and len(set(secondary)) != len(FACE_DIRECTIONS):
            raise CalibrationError("error.goal_resolution", "goal")
    return secondary


def _plan_faces(
    settings: Settings,
    secondary: tuple[float, ...],
    tower_width_mm: float,
    wall_width_mm: float,
    extrusion_area_mm2: float,
    axis_speed_limits_mm_s: tuple[float, float],
    axis_acceleration_limits_mm_s2: tuple[float, float],
) -> list[Face]:
    faces = []
    for index, (name, direction) in enumerate(FACE_DIRECTIONS):
        value = secondary[index]
        fast_mm_s = settings.fast_speed_mm_s
        slow_mm_s = settings.slow_speed_mm_s
        slow_length_mm = settings.slow_line_length_mm
        if settings.goal == Goal.NONE:
            slow_length_mm = min(slow_length_mm * 2**index, tower_width_mm / 2)
            value = slow_length_mm
        if settings.goal == Goal.FLOW:
            fast_mm_s = value / extrusion_area_mm2
        fast_mm_s = commanded_speed_mm_s(fast_mm_s)
        if settings.goal == Goal.FLOW:
            slow_mm_s = max(slow_mm_s, fast_mm_s - settings.max_speed_delta_mm_s)
        slow_mm_s = commanded_speed_mm_s(slow_mm_s)
        if fast_mm_s <= slow_mm_s:
            field = "slow_speed_mm_s" if settings.goal != Goal.FLOW else "flow_start_mm3_s"
            raise CalibrationError("error.speed_order", field)
        shortest_side_mm = tower_width_mm - (2 * settings.perimeter_count - 1) * wall_width_mm
        if slow_length_mm >= shortest_side_mm:
            raise CalibrationError("error.tower_width", "tower_width_mm")
        axis = 0 if direction[0] else 1
        axis_speed_mm_s = axis_speed_limits_mm_s[axis]
        acceleration_mm_s2 = min(
            value if settings.goal == Goal.ACCELERATION else settings.acceleration_mm_s2,
            axis_acceleration_limits_mm_s2[axis],
        )
        fast_length_mm = (shortest_side_mm - slow_length_mm) / 2
        # The fast portion borders a slow one. Even with favorable cornering
        # it has only this much distance to accelerate from, or brake to, it.
        slow_boundary_mm_s = min(slow_mm_s, axis_speed_mm_s)
        reachable_speed_mm_s = min(
            axis_speed_mm_s,
            sqrt(slow_boundary_mm_s**2 + 2 * acceleration_mm_s2 * fast_length_mm),
        )
        faces.append(
            Face(
                name,
                direction,
                slow_mm_s,
                fast_mm_s,
                slow_length_mm,
                value,
                fast_mm_s * extrusion_area_mm2,
                reachable_speed_mm_s,
            ),
        )
    return faces


def _validate_flow(settings: Settings, faces: list[Face], extrusion_area_mm2: float) -> None:
    if (
        settings.goal == Goal.FLOW
        and settings.goal_start != settings.goal_end
        and len({round(face.commanded_flow_mm3_s, 3) for face in faces}) != len(faces)
    ):
        raise CalibrationError("error.goal_resolution", "goal")
    if settings.goal == Goal.FLOW and any(
        face.fast_speed_mm_s - face.slow_speed_mm_s < MIN_SPEED_DIFFERENCE_MM_S for face in faces
    ):
        required_flow = flow_start_for_speed_difference(
            extrusion_area_mm2,
            settings.slow_speed_mm_s,
            settings.max_speed_delta_mm_s,
            MIN_SPEED_DIFFERENCE_MM_S,
        )
        raise CalibrationError(
            "error.flow_speed_delta",
            "flow_start_mm3_s",
            minimum=MIN_SPEED_DIFFERENCE_MM_S,
            flow=required_flow,
        )


def _coefficients(
    settings: Settings,
    layer_count: int,
    segment_count: int,
) -> tuple[float, ...]:
    # Each face can emit three moves and one firmware setting. Allow two
    # perimeter tags and one connector, plus layer tags, Z, PA and fan.
    lines_per_wall_layer = 5 + settings.perimeter_count * (3 + len(FACE_DIRECTIONS) * 4)
    try:
        require_tower_budget(layer_count, lines_per_wall_layer)
    except CalibrationError as error:
        if error.field == "segment_count":
            raise CalibrationError(error.key, "pa_step", **error.values) from None
        raise

    coefficients = stepped_values(
        settings.pa_start,
        settings.pa_end,
        settings.pa_step,
        segment_count,
        PRESSURE_ADVANCE_DECIMAL_PLACES,
    )
    if settings.pa_start != settings.pa_end and len(set(coefficients)) != segment_count:
        raise CalibrationError("error.pa_resolution", "pa_step")
    return coefficients


def make_plan(
    settings: Settings,
    bed: Bed,
    *,
    axis_speed_limits_mm_s: tuple[float, float] = (inf, inf),
    axis_acceleration_limits_mm_s2: tuple[float, float] = (inf, inf),
) -> Plan:
    """Place a complete K3D tower or raise an error associated with the relevant field.

    Resolve bead dimensions before quantizing segment height. In flow mode,
    determine the commanded fast speed using the bead section and deposition
    factor, then leave room for acceleration and deceleration on each side.
    Validate the raft and purge footprint against Orca's actual bed polygons.
    Optional X/Y limits inform the speed estimate. Unknown limits are infinite.
    """
    if settings.goal == Goal.SMOOTH_TIME and settings.firmware != "klipper":
        raise CalibrationError("error.smoothing_firmware", "goal")
    bead = wall_bead(
        settings.nozzle_diameter_mm,
        settings.layer_height_limit_mm,
        settings.goal,
        settings.fast_speed_mm_s,
    )
    wall_width_mm, layer_height_mm = bead.width_mm, bead.height_mm
    if layer_height_mm + settings.z_offset_mm <= 0:
        raise CalibrationError("error.bed_or_z", "z_offset_mm")
    layers_per_segment = max(
        5,
        int(Decimal(str(settings.segment_height_mm)) // Decimal(str(layer_height_mm))),
    )
    segment_count = sweep_segment_count(
        settings.pa_start,
        settings.pa_end,
        settings.pa_step,
    )
    layer_count = layers_per_segment * segment_count
    total_height_mm = layer_count * layer_height_mm + settings.z_offset_mm
    if settings.printable_height_mm > 0 and total_height_mm > settings.printable_height_mm:
        raise CalibrationError(
            "error.tower_height",
            "pa_step",
            height=rounded(total_height_mm, 2),
            limit=settings.printable_height_mm,
        )
    coefficients = _coefficients(settings, layer_count, segment_count)

    tower_width_mm = settings.tower_width_mm
    extrusion_area_mm2 = bead.area_mm2 * settings.flow_percent / 100
    secondary = _face_values(settings)

    if settings.goal == Goal.FLOW:
        max_speed_mm_s = commanded_speed_mm_s(secondary[-1] / extrusion_area_mm2)
        if max_speed_mm_s > MAX_FAST_SPEED_MM_S:
            raise CalibrationError(
                "error.flow_speed_limit",
                "flow_end_mm3_s",
                speed=rounded(max_speed_mm_s, 3),
                limit=MAX_FAST_SPEED_MM_S,
            )
        # Each fast portion must allow both acceleration and deceleration.
        ramp_mm = max_speed_mm_s**2 / (2 * settings.acceleration_mm_s2) + 1
        # Inner perimeters have shorter sides than the outer perimeter.
        fast_portion_allowance_mm = (2 * settings.perimeter_count - 1) * wall_width_mm
        tower_width_mm = max(
            tower_width_mm,
            4 * ramp_mm + settings.slow_line_length_mm + fast_portion_allowance_mm,
        )

    faces = _plan_faces(
        settings,
        secondary,
        tower_width_mm,
        wall_width_mm,
        extrusion_area_mm2,
        axis_speed_limits_mm_s,
        axis_acceleration_limits_mm_s2,
    )

    _validate_flow(settings, faces, extrusion_area_mm2)

    working_area = bed.working_area()
    center = (
        (working_area.min_x + working_area.max_x) / 2,
        (working_area.min_y + working_area.max_y) / 2,
    )
    raft_size_mm = tower_width_mm + 10
    purge_width_mm = rounded(settings.nozzle_diameter_mm * 1.5, 2)
    purge_length_mm = min(100, working_area.width_mm - 10)
    purge_y = center[1] - tower_width_mm / 2 - 15
    purge_min_x, purge_max_x = center[0] - purge_length_mm / 2, center[0] + purge_length_mm / 2
    purge = (
        (purge_min_x, purge_y),
        (purge_max_x, purge_y),
        (purge_max_x, purge_y + purge_width_mm),
        (purge_min_x, purge_y + purge_width_mm),
    )
    raft = raft_path(center, raft_size_mm, purge_width_mm)
    start_x, start_y = (
        raft.points[0][0] - raft.line_width_mm * 0.75,
        raft.points[0][1] + raft.line_width_mm * 0.75,
    )
    outline = (
        (start_x, start_y),
        (start_x + raft_size_mm, start_y),
        (start_x + raft_size_mm, start_y - raft_size_mm),
        (start_x, start_y - raft_size_mm),
        (start_x, start_y),
    )
    raft_bounds = bounds(outline + raft.points, raft.line_width_mm / 2)
    purge_bounds = bounds(purge, purge_width_mm / 2)
    if not bed.contains(raft_bounds) or not bed.contains(purge_bounds):
        field = "flow_end_mm3_s" if settings.goal == Goal.FLOW else "tower_width_mm"
        raise CalibrationError("error.bed_fit", field)
    envelope = Rectangle(
        min(raft_bounds.min_x, purge_bounds.min_x),
        min(raft_bounds.min_y, purge_bounds.min_y),
        max(raft_bounds.max_x, purge_bounds.max_x),
        max(raft_bounds.max_y, purge_bounds.max_y),
    )
    segments = tuple(
        Segment(
            index + 1,
            coefficient,
            (max(1, index * layers_per_segment) + 1) * layer_height_mm + settings.z_offset_mm,
        )
        for index, coefficient in enumerate(coefficients)
    )
    return Plan(
        center,
        envelope,
        tower_width_mm,
        layer_height_mm,
        wall_width_mm,
        purge_width_mm,
        raft.line_width_mm,
        purge,
        outline,
        raft.points,
        layers_per_segment,
        segments,
        tuple(faces),
        any(
            face.fast_speed_mm_s - face.slow_speed_mm_s < settings.min_speed_delta_mm_s
            for face in faces
        ),
    )
