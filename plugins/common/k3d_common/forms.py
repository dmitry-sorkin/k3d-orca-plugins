"""Validate calculator forms with a shared schema and override precedence."""

import json
import re
from dataclasses import asdict, dataclass
from math import isfinite
from typing import Any, Generic, TypeVar, cast

from .errors import CalibrationError
from .geometry import Bed, Point, Polygon, polygon_edges, segment_crossings

FieldValue = str | bool | int | float | Polygon | tuple[Polygon, ...] | None
Values = dict[str, FieldValue]
_S = TypeVar("_S")
_V = TypeVar("_V", str, int, float, bool)


@dataclass(frozen=True)
class ResolvedFields:
    values: Values
    errors: list[CalibrationError]


@dataclass(frozen=True)
class CalibrationInputs(Generic[_S]):
    settings: _S
    bed: Bed
    klipper_object_definition: bool = False


class ValidatedFields:
    """Read the schema's normalized values and detect schema/constructor drift."""

    def __init__(self, values: Values) -> None:
        self.values = values

    def get(self, key: str, expected: type[_V]) -> _V:
        value = self.values[key]
        if expected is float and type(value) is int:
            value = float(value)
        if not isinstance(value, expected):
            raise CalibrationError("error.required", key)
        return value

    def bed(self) -> Bed:
        # The polygon parser has already checked every coordinate and edge.
        return Bed(
            cast("Polygon", self.values["bed_polygon"]),
            cast("tuple[Polygon, ...]", self.values["bed_exclusions"]),
        )


@dataclass(frozen=True)
class Field:
    """One form input with a stable ID, display group and validation rules.

    Numeric bounds are inclusive. A numeric field can accept zero separately
    when it has a dedicated meaning. A missing default makes the field require
    either a profile value or a manual override. The UI uses the same unit
    and bounds as the Python validator.
    """

    key: str
    group: str
    kind: str
    unit: str = ""
    minimum: float | None = None
    maximum: float | None = None
    default: FieldValue = None
    choices: tuple[str, ...] = ()
    when: tuple[tuple[str, tuple[str | bool, ...]], ...] = ()
    allow_zero: bool = False


def field_schema(fields: tuple[Field, ...]) -> list[dict[str, Any]]:
    """Serialize the ordered field schema for the WebView state message."""
    return [asdict(field) for field in fields]


def polygon(
    value: Any,
    *,
    minimum_area_mm2: float = 0.5,
    allow_compound: bool = False,
) -> Polygon:
    """Validate raw XY coordinates and remove an optional closing duplicate.

    Reject duplicate vertices, crossing edges, and areas below the supplied
    threshold unless ``allow_compound`` is set. That mode mirrors Orca's
    bed-keep-out validation: repeated and touching vertices are part of one
    even-odd region, while crossing edges and zero-area shapes are rejected.
    Machine collision volumes may use a smaller threshold than the editable
    bed polygon. Invalid input raises ValueError.
    """
    if not isinstance(value, (list, tuple)) or not 3 <= len(value) <= 256:
        raise ValueError
    points = []
    for pair in value:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise ValueError
        x, y = map(float, pair)
        if not isfinite(x) or not isfinite(y) or abs(x) > 10000 or abs(y) > 10000:
            raise ValueError
        points.append((x, y))
    if points[-1] == points[0]:
        points.pop()
    if len(points) < 3 or (not allow_compound and len(set(points)) != len(points)):
        raise ValueError
    boundary = tuple(points)
    twice_area_mm2 = sum(a[0] * b[1] - b[0] * a[1] for a, b in polygon_edges(boundary))
    if not twice_area_mm2 or abs(twice_area_mm2) < 2 * minimum_area_mm2:
        raise ValueError
    if allow_compound:
        _check_compound_crossings(boundary)
    else:
        _check_crossings(boundary)
    return boundary


def _check_crossings(boundary: Polygon) -> None:
    edges = tuple(polygon_edges(boundary))
    for index, (start, end) in enumerate(edges):
        # Adjacent edges intentionally share a vertex, including across the seam.
        last = len(edges) - 1 if index == 0 else len(edges)
        if any(segment_crossings(start, end, *edge) for edge in edges[index + 2 : last]):
            raise ValueError


def _check_compound_crossings(boundary: Polygon) -> None:
    """Reject only proper edge crossings, as Orca's bed keep-out check does."""
    edges = tuple(polygon_edges(boundary))
    for index, (start, end) in enumerate(edges):
        last = len(edges) - 1 if index == 0 else len(edges)
        if any(_edges_cross(start, end, *edge) for edge in edges[index + 2 : last]):
            raise ValueError


def _edges_cross(
    first_start: Point,
    first_end: Point,
    second_start: Point,
    second_end: Point,
) -> bool:
    """Return whether two edges cross strictly, ignoring touches and collinear overlaps."""

    def side(start: Point, end: Point, point: Point) -> int:
        cross = (end[0] - start[0]) * (point[1] - start[1]) - (end[1] - start[1]) * (
            point[0] - start[0]
        )
        if abs(cross) <= 1e-9:
            return 0
        return 1 if cross > 0 else -1

    return (
        side(first_start, first_end, second_start) * side(first_start, first_end, second_end) < 0
        and side(second_start, second_end, first_start) * side(second_start, second_end, first_end)
        < 0
    )


_NUMBER_PREFIX = re.compile(
    r"\s*[+-]?(?:(?:\d+(?:\.\d*)?)|(?:\.\d+))(?:[eE][+-]?\d+)?",
)


def _serialized_coordinate(text: str) -> float:
    """Parse the numeric prefix of one coordinate like Orca's stream extraction."""
    match = _NUMBER_PREFIX.match(text)
    return float(match.group(0)) if match else 0.0


def points_from_config(value: Any) -> list[list[float]]:
    """Decode Orca's point serialization or native point tuples.

    The plugin host returns ``ConfigOptionPoints::serialize()`` text with
    lowercase ``x`` separators. Accept it with the same leniency as Orca's
    ``ConfigOptionPoints::deserialize``: split at commas, split each item at
    the first ``x``, read a numeric prefix and default missing or unreadable
    coordinates to zero. JSON lists of point strings are joined with commas,
    while nested numeric pairs are used directly.
    """
    if isinstance(value, str):
        if not value:
            return []
        points = []
        items = value.split(",")
        # std::getline does not emit a final empty item after a trailing comma.
        if items[-1] == "":
            items.pop()
        for item in items:
            x_text, separator, y_text = item.partition("x")
            points.append(
                [
                    _serialized_coordinate(x_text),
                    _serialized_coordinate(y_text) if separator else 0.0,
                ],
            )
        return points
    if isinstance(value, (list, tuple)):
        if value and all(isinstance(point, str) for point in value):
            return points_from_config(",".join(value))
        return [list(point) for point in value]
    return []


def _decode_point_list(value: Any) -> Any:
    """Decode JSON or Orca's ``XxY,XxY`` point serialization into a point list."""
    if isinstance(value, str):
        try:
            decoded = json.loads(value.strip())
        except (ValueError, RecursionError):
            return points_from_config(value)
        if isinstance(decoded, str):
            return points_from_config(decoded)
        value = decoded
    if (
        isinstance(value, (list, tuple))
        and value
        and all(isinstance(point, str) for point in value)
    ):
        return points_from_config(value)
    return value


def _decode_polygons(value: Any) -> Any:
    """Decode one or more polygons, including a flat single-polygon Orca list."""
    value = _decode_point_list(value)
    if isinstance(value, (list, tuple)) and value:
        first = value[0]
        if (
            isinstance(first, (list, tuple))
            and len(first) == 2
            and not isinstance(first[0], (list, tuple))
            and not isinstance(first[1], (list, tuple))
        ):
            return (value,)
        return tuple(_decode_point_list(points) for points in value)
    return value


def parse_field(field: Field, value: Any) -> FieldValue:
    """Normalize and validate a single value according to its schema.

    Decimal form input accepts a comma or period. Integer fields reject
    fractional values. Invalid values raise CalibrationError carrying the
    field key and any numeric bounds needed by the localized error.
    """
    if value is None:
        raise CalibrationError("error.required", field.key)
    if field.kind == "choice":
        if not isinstance(value, str) or value not in field.choices:
            key = "error.firmware" if field.key == "firmware" else "error.choice"
            raise CalibrationError(key, field.key)
        return value
    if field.kind == "boolean":
        if type(value) is not bool:
            raise CalibrationError("error.required", field.key)
        return value
    if field.kind in {"polygon", "polygons"}:
        return _parse_polygons(field, value)
    if field.kind == "code":
        return _parse_code(field, value)
    return _parse_number(field, value)


def _parse_polygons(field: Field, value: Any) -> Polygon | tuple[Polygon, ...]:
    compound = field.key == "bed_exclusions"
    try:
        if field.kind == "polygon":
            return polygon(_decode_point_list(value))
        value = _decode_polygons(value)
        if not isinstance(value, (list, tuple)) or len(value) > 32:
            raise ValueError
        return tuple(
            polygon(
                points,
                minimum_area_mm2=0.0 if compound else 0.5,
                allow_compound=compound,
            )
            for points in value
        )
    except (TypeError, ValueError, OverflowError) as error:
        raise CalibrationError("error.polygon", field.key) from error


def _parse_code(field: Field, value: Any) -> str:
    if not isinstance(value, str) or len(value) > 200000 or "\x00" in value:
        raise CalibrationError("error.required", field.key)
    if field.key == "start_gcode" and not any(
        line.split(";")[0].strip() for line in value.splitlines()
    ):
        raise CalibrationError("error.start_gcode", field.key)
    return value


def _parse_number(field: Field, value: Any) -> float | int:
    try:
        number = float(str(value).replace(",", "."))
    except (TypeError, ValueError, OverflowError) as error:
        key = "error.range_or_zero" if field.allow_zero else "error.range"
        raise CalibrationError(
            key,
            field.key,
            minimum=field.minimum,
            maximum=field.maximum,
            format=True,
        ) from error
    within_range = (field.minimum is None or field.minimum <= number) and (
        field.maximum is None or number <= field.maximum
    )
    if not isfinite(number) or not (within_range or (field.allow_zero and number == 0)):
        key = "error.range_or_zero" if field.allow_zero else "error.range"
        raise CalibrationError(key, field.key, minimum=field.minimum, maximum=field.maximum)
    if field.kind == "integer":
        if not number.is_integer():
            key = "error.range_or_zero" if field.allow_zero else "error.range"
            raise CalibrationError(
                key,
                field.key,
                minimum=field.minimum,
                maximum=field.maximum,
                format=True,
            )
        return int(number)
    return number


def resolve_fields(
    fields: tuple[Field, ...],
    orca_values: dict[str, tuple[Any, str]],
    overrides: dict[str, Any],
) -> ResolvedFields:
    """Resolve manual overrides, merged Orca values, and defaults in that order.

    Orca values carry both the value and the source config key. Return the
    normalized values and all field errors so the UI can mark every issue.
    Callers should only construct a test when the error list is empty.
    """
    values: Values = {}
    errors: list[CalibrationError] = []
    for field in fields:
        if any(values.get(key) not in choices for key, choices in field.when):
            values[field.key] = field.default
            continue
        value = overrides.get(field.key, orca_values.get(field.key, (field.default, None))[0])
        try:
            values[field.key] = parse_field(field, value)
        except CalibrationError as error:
            errors.append(error)
    return ResolvedFields(values, errors)
