"""Place two K3D towers and derive a bottom-to-top retraction sweep."""

from collections.abc import Iterator
from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal

from ...common.errors import CalibrationError
from ...common.geometry import Bed, Point, bounds
from ...common.jobs import require_tower_budget
from ...common.paths import diagonal_zigzag

DEFAULT_TOWER_WIDTH_MM = 15.0
DEFAULT_RAFT_WIDTH_MM = 30.0
PURGE_GAP_MM = 10.0
MAX_SEGMENTS = 100
Path = tuple[Point, ...]
Perimeters = tuple[Path, Path]


@dataclass(frozen=True)
class Settings:
    """Physical dimensions are in mm and speeds are in mm/s.

    Each segment uses its own retract length and speed on both E moves.
    A printable height of zero means unknown. A PA value of None keeps
    the pressure advance configured by the machine start sequence.
    """

    firmware: str
    printable_height_mm: float
    relative_extrusion: bool
    z_offset_mm: float
    travel_speed_mm_s: float
    filament_diameter_mm: float
    nozzle_temperature_c: int
    bed_temperature_c: int
    chamber_temperature_c: int
    fan_percent: int
    flow_percent: float
    layer_height_mm: float
    outer_wall_line_width_mm: float
    first_layer_line_width_mm: float
    print_speed_mm_s: float
    first_layer_speed_mm_s: float
    acceleration_mm_s2: float
    pressure_advance: float | None
    retract_length_bottom_mm: float
    retract_length_top_mm: float
    retract_length_step_mm: float
    retract_speed_bottom_mm_s: float
    retract_speed_top_mm_s: float
    retract_speed_step_mm_s: float
    segment_height_mm: float
    tower_spacing_mm: float
    tower_width_mm: float
    raft_width_mm: float
    hard_mode: bool
    start_gcode: str
    end_gcode: str


@dataclass(frozen=True)
class Segment:
    """One sweep value pair and the commanded Z of its first wall layer."""

    number: int
    retract_length_mm: float
    retract_speed_mm_s: float
    first_z_mm: float


@dataclass(frozen=True)
class Tower:
    """Raft and perimeter paths for the normal and separator wall widths."""

    raft: Path
    perimeters: Perimeters
    separator_perimeters: Perimeters


@dataclass(frozen=True)
class Layer:
    """One layer with its segment values and the two ordered tower paths."""

    number: int
    z_mm: float
    segment: Segment
    tower_paths: tuple[Perimeters, Perimeters]


@dataclass(frozen=True)
class Plan:
    """Print geometry and segment values shared by the table and the renderer."""

    left_tower: Tower
    right_tower: Tower
    purge: Path
    raft_line_width_mm: float
    first_z_mm: float
    layers_per_segment: int
    segments: tuple[Segment, ...]

    def wall_layers(self, settings: Settings) -> Iterator[Layer]:
        """Yield layers after the raft in the original K3D tower order.

        The normal mode starts even indices on the left so the tower
        finished on one layer is printed first on the next. Hard mode
        always starts on the right, adding a cross-bed travel at layer
        change. The first layer of each later segment is wider.
        """
        for index in range(1, len(self.segments) * self.layers_per_segment):
            segment_index, layer_in_segment = divmod(index, self.layers_per_segment)
            left_first = not settings.hard_mode and index % 2 == 0
            first, second = (
                (self.left_tower, self.right_tower)
                if left_first
                else (self.right_tower, self.left_tower)
            )
            paths = (
                (first.perimeters, second.perimeters)
                if layer_in_segment
                else (first.separator_perimeters, second.separator_perimeters)
            )
            yield Layer(
                index + 1,
                self.first_z_mm + index * settings.layer_height_mm,
                self.segments[segment_index],
                paths,
            )


def square_path(center: Point, size_mm: float, *, right_side: bool) -> Path:
    """Close a clockwise square, moving the right tower seam one corner."""
    x, y = center
    radius_mm = size_mm / 2
    points = (
        (x + radius_mm, y - radius_mm),
        (x - radius_mm, y - radius_mm),
        (x - radius_mm, y + radius_mm),
        (x + radius_mm, y + radius_mm),
    )
    if right_side:
        points = (*points[1:], points[0])
    return (*points, points[0])


def make_tower(
    center: Point,
    size_mm: float,
    wall_width_mm: float,
    raft: Path,
    *,
    right_side: bool,
) -> Tower:
    """Plan the inner and outer walls and the raised marker at each boundary."""

    def perimeters(size_mm: float) -> Perimeters:
        return (
            square_path(center, size_mm - 2.3 * wall_width_mm, right_side=right_side),
            square_path(center, size_mm - 0.5 * wall_width_mm, right_side=right_side),
        )

    return Tower(
        raft,
        perimeters(size_mm),
        perimeters(size_mm + wall_width_mm / 2),
    )


def _step_count(span: Decimal, step: Decimal, field: str) -> int:
    """Derive a segment count from one range and its exact step."""
    if step <= 0:
        raise CalibrationError("error.range", field)
    count = int((span / step).to_integral_value(rounding=ROUND_CEILING)) + 1
    if count > MAX_SEGMENTS:
        raise CalibrationError("error.step_limit", field, count=count)
    return count


def _segment_count(settings: Settings) -> tuple[int, str]:
    """Require both changing ranges to produce the same number of exact steps."""
    length_count: int | None = None
    speed_count: int | None = None
    length_field = "retract_length_step_mm"
    speed_field = "retract_speed_step_mm_s"
    length_span = abs(
        Decimal(str(settings.retract_length_top_mm))
        - Decimal(str(settings.retract_length_bottom_mm)),
    )
    if length_span:
        length_count = _step_count(
            length_span,
            Decimal(str(settings.retract_length_step_mm)),
            length_field,
        )
    speed_span = abs(
        Decimal(str(settings.retract_speed_top_mm_s))
        - Decimal(str(settings.retract_speed_bottom_mm_s)),
    )
    if speed_span:
        speed_count = _step_count(
            speed_span,
            Decimal(str(settings.retract_speed_step_mm_s)),
            speed_field,
        )
    if length_count is None:
        if speed_count is None:
            raise CalibrationError("error.no_sweep")
        return speed_count, speed_field
    if speed_count is None:
        return length_count, length_field
    if length_count != speed_count:
        raise CalibrationError(
            "error.step_mismatch",
            length_count=length_count,
            speed_count=speed_count,
        )
    return length_count, length_field


def _stepped_values(start: float, end: float, step: float, count: int) -> tuple[float, ...]:
    """Advance by the exact step and append the endpoint as the final value if needed."""
    start_decimal = Decimal(str(start))
    end_decimal = Decimal(str(end))
    if start_decimal == end_decimal:
        value = float(start_decimal.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP))
        return (value,) * count
    increment = abs(Decimal(str(step)))
    direction = 1 if end_decimal > start_decimal else -1
    precision = Decimal("0.001")
    values = (
        end_decimal if index == count - 1 else start_decimal + direction * increment * index
        for index in range(count)
    )
    return tuple(float(value.quantize(precision, rounding=ROUND_HALF_UP)) for value in values)


def make_plan(settings: Settings, bed: Bed) -> Plan:
    """Place both rafts and the purge within the printable XY and Z limits.

    The raft uses the first layer of the first segment. Round the nominal
    segment height down to whole layers. Require that the first segment
    contains at least one wall layer. Zero E displacement is a valid
    sweep endpoint. Reject an unprintable plan with a localized field error.
    """
    height_mm = settings.layer_height_mm
    if (
        height_mm
        > min(settings.first_layer_line_width_mm, settings.outer_wall_line_width_mm) * 0.75
    ):
        raise CalibrationError("error.layer_width", "layer_height_mm")
    first_z_mm = height_mm + settings.z_offset_mm
    if first_z_mm <= 0 or abs(settings.z_offset_mm) > height_mm:
        raise CalibrationError("error.bed_or_z", "z_offset_mm")
    layers_per_segment = int(Decimal(str(settings.segment_height_mm)) // Decimal(str(height_mm)))
    if layers_per_segment < 2:
        raise CalibrationError("error.segment_layers", "segment_height_mm")
    segment_count, segment_step_field = _segment_count(settings)
    layer_count = layers_per_segment * segment_count
    final_z_mm = float(Decimal(str(height_mm)) * layer_count + Decimal(str(settings.z_offset_mm)))
    if settings.printable_height_mm > 0 and final_z_mm > settings.printable_height_mm:
        raise CalibrationError(
            "error.tower_height",
            segment_step_field,
            height=round(final_z_mm, 3),
            limit=settings.printable_height_mm,
        )
    # Each square tower has eight side moves, a connector, three travel
    # commands and three feature tags. The layer adds Z, tags and a fan ramp.
    require_tower_budget(layer_count, 2 * (8 + 1 + 3 + 3) + 4)
    if settings.tower_width_mm <= 2.3 * settings.outer_wall_line_width_mm:
        raise CalibrationError("error.tower_width", "tower_width_mm")
    if settings.raft_width_mm < settings.tower_width_mm + settings.outer_wall_line_width_mm:
        raise CalibrationError("error.raft_width", "raft_width_mm")
    if settings.tower_spacing_mm < settings.raft_width_mm:
        raise CalibrationError("error.raft_spacing", "tower_spacing_mm")

    usable = bed.working_area()
    center_x = (usable.min_x + usable.max_x) / 2
    center_y = (usable.min_y + usable.max_y) / 2
    left_x = center_x - settings.tower_spacing_mm / 2
    right_x = center_x + settings.tower_spacing_mm / 2
    first_width_mm = settings.first_layer_line_width_mm
    try:
        raft = diagonal_zigzag(
            (left_x, center_y),
            settings.raft_width_mm - first_width_mm,
            first_width_mm,
        )
    except ValueError as error:
        raise CalibrationError("error.raft_width", "raft_width_mm") from error
    right_path = tuple((x + settings.tower_spacing_mm, y) for x, y in raft.points)
    # The purge stays PURGE_GAP_MM in front of the rafts and spans their outer edges.
    raft_half_mm = settings.raft_width_mm / 2
    purge_y = center_y - raft_half_mm - PURGE_GAP_MM
    purge = (
        (left_x - raft_half_mm, purge_y),
        (right_x + raft_half_mm, purge_y),
        (right_x + raft_half_mm, purge_y + first_width_mm),
        (left_x - raft_half_mm, purge_y + first_width_mm),
    )
    footprints = (
        bounds(purge, first_width_mm / 2),
        bounds(raft.points, raft.line_width_mm / 2),
        bounds(right_path, raft.line_width_mm / 2),
    )
    if not all(bed.contains(footprint) for footprint in footprints):
        raise CalibrationError("error.bed_fit", "tower_spacing_mm")

    # The raft footprints enclose the tower perimeters and markers.
    left_tower = make_tower(
        (left_x, center_y),
        settings.tower_width_mm,
        settings.outer_wall_line_width_mm,
        raft.points,
        right_side=False,
    )
    right_tower = make_tower(
        (right_x, center_y),
        settings.tower_width_mm,
        settings.outer_wall_line_width_mm,
        right_path,
        right_side=True,
    )
    retract_lengths = _stepped_values(
        settings.retract_length_bottom_mm,
        settings.retract_length_top_mm,
        settings.retract_length_step_mm,
        segment_count,
    )
    retract_speeds = _stepped_values(
        settings.retract_speed_bottom_mm_s,
        settings.retract_speed_top_mm_s,
        settings.retract_speed_step_mm_s,
        segment_count,
    )
    segments = tuple(
        Segment(
            index + 1,
            retract_lengths[index],
            retract_speeds[index],
            round(first_z_mm + max(1, index * layers_per_segment) * height_mm, 3),
        )
        for index in range(segment_count)
    )
    return Plan(
        left_tower,
        right_tower,
        purge,
        raft.line_width_mm,
        first_z_mm,
        layers_per_segment,
        segments,
    )
