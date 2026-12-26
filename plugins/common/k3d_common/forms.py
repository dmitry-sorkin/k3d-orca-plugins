"""Validate calculator forms with a shared schema and override precedence."""

import json
from dataclasses import asdict, dataclass
from math import isfinite

from .errors import CalibrationError
from .geometry import Polygon, polygon_edges, segment_crossings
from .profiles import points_from_config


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
    default: object = None
    choices: tuple[str, ...] = ()
    when: tuple[tuple[str, tuple[str | bool, ...]], ...] = ()
    allow_zero: bool = False


def field_schema(fields: tuple[Field, ...]) -> list[dict[str, object]]:
    """Serialize the ordered field schema for the WebView state message."""
    return [asdict(field) for field in fields]


def polygon(value: object, *, minimum_area_mm2: float = 0.5) -> Polygon:
    """Validate raw XY coordinates and remove an optional closing duplicate.

    Reject duplicate vertices, crossing edges, and areas below the supplied
    threshold. Machine collision volumes may use a smaller threshold than
    the editable bed polygon. Invalid input raises ValueError.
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
    if len(points) < 3 or len(set(points)) != len(points):
        raise ValueError
    boundary = tuple(points)
    twice_area_mm2 = sum(
        a[0] * b[1] - b[0] * a[1] for a, b in polygon_edges(boundary)
    )
    if not twice_area_mm2 or abs(twice_area_mm2) < 2 * minimum_area_mm2:
        raise ValueError
    edges = tuple(polygon_edges(boundary))
    for index, (start, end) in enumerate(edges):
        # Adjacent edges intentionally share a vertex, including across the seam.
        last = len(edges) - 1 if index == 0 else len(edges)
        if any(segment_crossings(start, end, *edge) for edge in edges[index + 2:last]):
            raise ValueError
    return boundary


def _decode_point_list(value: object) -> object:
    """Decode JSON or Orca's ``XxY,XxY`` point serialization into a point list."""
    if isinstance(value, str):
        try:
            decoded = json.loads(value.strip())
        except (ValueError, RecursionError):
            return points_from_config(value)
        if isinstance(decoded, str):
            return points_from_config(decoded)
        value = decoded
    if (isinstance(value, (list, tuple)) and value
            and all(isinstance(point, str) for point in value)):
        return points_from_config(value)
    return value


def _decode_polygons(value: object) -> object:
    """Decode one or more polygons, including a flat single-polygon Orca list."""
    value = _decode_point_list(value)
    if isinstance(value, (list, tuple)) and value:
        first = value[0]
        if (isinstance(first, (list, tuple)) and len(first) == 2
                and not isinstance(first[0], (list, tuple))
                and not isinstance(first[1], (list, tuple))):
            return (value,)
        return tuple(_decode_point_list(points) for points in value)
    return value


def parse_field(field: Field, value: object) -> object:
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
        try:
            if field.kind == "polygon":
                return polygon(_decode_point_list(value))
            value = _decode_polygons(value)
            if not isinstance(value, (list, tuple)) or len(value) > 32:
                raise ValueError
            return tuple(polygon(points) for points in value)
        except (TypeError, ValueError, OverflowError) as error:
            raise CalibrationError("error.polygon", field.key) from error
    if field.kind == "code":
        if not isinstance(value, str) or len(value) > 200000 or "\x00" in value:
            raise CalibrationError("error.required", field.key)
        if field.key == "start_gcode" and not any(line.split(";")[0].strip() for line in value.splitlines()):
            raise CalibrationError("error.start_gcode", field.key)
        return value
    try:
        number = float(str(value).replace(",", "."))
    except (TypeError, ValueError, OverflowError) as error:
        key = "error.range_or_zero" if field.allow_zero else "error.range"
        raise CalibrationError(key, field.key, minimum=field.minimum, maximum=field.maximum,
                               format=True) from error
    if not isfinite(number) or not (field.minimum <= number <= field.maximum or field.allow_zero and number == 0):
        key = "error.range_or_zero" if field.allow_zero else "error.range"
        raise CalibrationError(key, field.key, minimum=field.minimum, maximum=field.maximum)
    if field.kind == "integer":
        if not number.is_integer():
            key = "error.range_or_zero" if field.allow_zero else "error.range"
            raise CalibrationError(key, field.key, minimum=field.minimum, maximum=field.maximum,
                                   format=True)
        return int(number)
    return number


def resolve_fields(fields: tuple[Field, ...], orca_values: dict[str, tuple[object, str]],
                   overrides: dict[str, object]) -> tuple[dict[str, object], list[CalibrationError]]:
    """Resolve manual overrides, merged Orca values, and defaults in that order.

    Orca values carry both the value and the source config key. Return the
    normalized values and all field errors so the UI can mark every issue.
    Callers should only construct a test when the error list is empty.
    """
    values, errors = {}, []
    for field in fields:
        if any(values.get(key) not in choices for key, choices in field.when):
            values[field.key] = field.default
            continue
        value = overrides.get(field.key, orca_values.get(field.key, (field.default, None))[0])
        try:
            values[field.key] = parse_field(field, value)
        except CalibrationError as error:
            errors.append(error)
    return values, errors
