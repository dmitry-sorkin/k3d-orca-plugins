"""Fit axis-aligned test footprints inside printable and exclusion polygons."""

from collections.abc import Iterator
from dataclasses import dataclass
from itertools import pairwise

from .errors import CalibrationError

Point = tuple[float, float]
"""One XY position in millimeters in the printer coordinate system."""

Polygon = tuple[Point, ...]
"""Ordered vertices of a simple boundary, without a repeated closing vertex."""


@dataclass(frozen=True)
class Rectangle:
    """Axis-aligned bounds in printer XY millimeters, including both edges."""

    min_x: float
    min_y: float
    max_x: float
    max_y: float

    @property
    def width_mm(self) -> float:
        """Return the X span of the rectangle."""
        return self.max_x - self.min_x

    @property
    def depth_mm(self) -> float:
        """Return the Y span of the rectangle."""
        return self.max_y - self.min_y

    def corners(self) -> tuple[Point, Point, Point, Point]:
        """Visit vertices counterclockwise from the minimum X and Y corner."""
        return (
            (self.min_x, self.min_y),
            (self.max_x, self.min_y),
            (self.max_x, self.max_y),
            (self.min_x, self.max_y),
        )


def bounds(points: tuple[Point, ...], padding_mm: float) -> Rectangle:
    """Return an XY bounding box expanded by the bead radius."""
    x, y = zip(*points, strict=True)
    return Rectangle(
        min(x) - padding_mm,
        min(y) - padding_mm,
        max(x) + padding_mm,
        max(y) + padding_mm,
    )


def polygon_edges(points: Polygon) -> Iterator[tuple[Point, Point]]:
    """Iterate adjacent vertex pairs, closing the last edge back to the first."""
    return zip(points, (*points[1:], points[0]), strict=True)


def contains_point(points: Polygon, x: float, y: float) -> bool:
    """Apply the even-odd rule to a point and include boundary hits.

    Edges are tested in printer XY. A small cross-product tolerance avoids
    rejecting points that land on a border due to floating-point rounding.
    """
    inside = False
    for (ax, ay), (bx, by) in polygon_edges(points):
        cross_product = (bx - ax) * (y - ay) - (by - ay) * (x - ax)
        if (
            abs(cross_product) < 1e-8
            and min(ax, bx) <= x <= max(ax, bx)
            and min(ay, by) <= y <= max(ay, by)
        ):
            return True
        if (ay > y) != (by > y) and x < ax + (bx - ax) * (y - ay) / (by - ay):
            inside = not inside
    return inside


def segment_crossings(
    start: Point,
    end: Point,
    edge_start: Point,
    edge_end: Point,
) -> tuple[float, ...]:
    """Return the fractions along a segment where it intersects a closed edge.

    A collinear overlap contributes both ends of the overlap. Closed
    endpoints matter for grazing a keep-out and for checking concave beds.
    """
    dx, dy = end[0] - start[0], end[1] - start[1]
    ex, ey = edge_end[0] - edge_start[0], edge_end[1] - edge_start[1]
    offset_x, offset_y = edge_start[0] - start[0], edge_start[1] - start[1]
    denominator = dx * ey - dy * ex
    if abs(denominator) > 1e-9:
        along = (offset_x * ey - offset_y * ex) / denominator
        across = (offset_x * dy - offset_y * dx) / denominator
        if -1e-9 <= along <= 1 + 1e-9 and -1e-9 <= across <= 1 + 1e-9:
            return (min(1.0, max(0.0, along)),)
        return ()
    length_squared = dx * dx + dy * dy
    if not length_squared or abs(offset_x * dy - offset_y * dx) > 1e-9:
        return ()
    first = (offset_x * dx + offset_y * dy) / length_squared
    second = first + (ex * dx + ey * dy) / length_squared
    low, high = max(0.0, min(first, second)), min(1.0, max(first, second))
    return (low, high) if low <= high else ()


def contains_segment(polygon: Polygon, start: Point, end: Point) -> bool:
    """Check the whole centerline, including intervals between concave edges."""
    if not (contains_point(polygon, *start) and contains_point(polygon, *end)):
        return False
    if start == end:
        return True
    fractions = sorted(
        {
            0.0,
            1.0,
            *(
                fraction
                for edge in polygon_edges(polygon)
                for fraction in segment_crossings(start, end, *edge)
            ),
        },
    )
    dx, dy = end[0] - start[0], end[1] - start[1]
    return all(
        contains_point(
            polygon,
            start[0] + dx * (left + right) / 2,
            start[1] + dy * (left + right) / 2,
        )
        for left, right in pairwise(fractions)
    )


def touches_rectangle(polygon: Polygon, rectangle: Rectangle) -> bool:
    """Return whether a polygon overlaps or touches a closed rectangle."""
    return contains_point(polygon, rectangle.min_x, rectangle.min_y) or any(
        segment_touches_rectangle(a, b, rectangle) for a, b in polygon_edges(polygon)
    )


def _is_simple_polygon(points: Polygon) -> bool:
    """Return whether the vertices form a simple, non-touching boundary."""
    if len(set(points)) != len(points):
        return False
    edges = tuple(polygon_edges(points))
    for index, (start, end) in enumerate(edges):
        last = len(edges) - 1 if index == 0 else len(edges)
        if any(segment_crossings(start, end, *edge) for edge in edges[index + 2 : last]):
            return False
    return True


def _trapezoids(points: Polygon) -> tuple[Polygon, ...]:
    """Split a weakly simple, even-odd polygon into simple vertical trapezoids.

    Orca accepts keep-out point lists that repeat vertices or overlap edges,
    for example joined rectangles or a ring. An even-odd sweep over the vertex
    X coordinates produces simple convex pieces. Their union is the same
    region, without the internal bridge edges that must not reject a footprint.
    """
    x_values = sorted({point[0] for point in points})
    edges = tuple(polygon_edges(points))
    pieces: list[Polygon] = []

    for left, right in pairwise(x_values):
        if right - left <= 1e-12:
            continue
        crossings = _vertical_crossings(edges, (left + right) / 2)
        for low, high in zip(crossings[0::2], crossings[1::2], strict=True):
            piece = _trapezoid(left, right, low, high)
            if piece is not None:
                pieces.append(piece)
    return tuple(pieces)


_Crossing = tuple[float, Point, Point]


def _line_y(start: Point, end: Point, x: float) -> float:
    """Return the Y of a non-vertical edge at a given X."""
    return start[1] + (end[1] - start[1]) * (x - start[0]) / (end[0] - start[0])


def _vertical_crossings(
    edges: tuple[tuple[Point, Point], ...],
    x: float,
) -> list[_Crossing]:
    """Return crossings of a vertical sweep line, sorted by Y."""
    crossings: list[_Crossing] = []
    for start, end in edges:
        if start[0] == end[0] or not min(start[0], end[0]) < x < max(start[0], end[0]):
            continue
        crossings.append((_line_y(start, end, x), start, end))
    if len(crossings) % 2:
        raise ValueError("Odd number of polygon crossings")
    crossings.sort(key=lambda crossing: crossing[0])
    return crossings


def _trapezoid(left: float, right: float, low: _Crossing, high: _Crossing) -> Polygon | None:
    """Build one simple piece between two adjacent sweep crossings."""
    if high[0] - low[0] <= 1e-12:
        return None
    corners = [
        (left, _line_y(low[1], low[2], left)),
        (right, _line_y(low[1], low[2], right)),
        (right, _line_y(high[1], high[2], right)),
        (left, _line_y(high[1], high[2], left)),
    ]
    piece: list[Point] = []
    for corner in corners:
        if (
            not piece
            or abs(corner[0] - piece[-1][0]) > 1e-12
            or abs(corner[1] - piece[-1][1]) > 1e-12
        ):
            piece.append(corner)
    if (
        len(piece) > 1
        and abs(piece[0][0] - piece[-1][0]) <= 1e-12
        and abs(piece[0][1] - piece[-1][1]) <= 1e-12
    ):
        piece.pop()
    if len(piece) < 3:
        return None
    twice_area = sum(a[0] * b[1] - b[0] * a[1] for a, b in polygon_edges(tuple(piece)))
    return tuple(piece) if twice_area else None


def _normalize_exclusion(polygon: Polygon) -> tuple[Polygon, ...]:
    """Return simple polygons covering one Orca keep-out region."""
    points = polygon
    if points and points[-1] == points[0]:
        points = points[:-1]
    if _is_simple_polygon(points):
        return (points,)
    return _trapezoids(points)


def segment_touches_rectangle(start: Point, end: Point, rectangle: Rectangle) -> bool:
    """Clip a segment to the rectangle's X and Y intervals.

    A tangent point or a segment along the edge counts as intersection.
    """
    enter, leave = 0.0, 1.0
    for origin, target, lower, upper in zip(
        start,
        end,
        (rectangle.min_x, rectangle.min_y),
        (rectangle.max_x, rectangle.max_y),
        strict=True,
    ):
        delta = target - origin
        if delta == 0:
            if not lower <= origin <= upper:
                return False
            continue
        near, far = sorted(((lower - origin) / delta, (upper - origin) / delta))
        enter, leave = max(enter, near), min(leave, far)
        if enter > leave:
            return False
    return True


@dataclass(frozen=True)
class Bed:
    """A printable region and zero or more keep-out polygons in printer XY.

    The field schema normalizes rim vertices before construction. A caller
    using the domain directly should supply valid, nonempty polygons. Orca
    keep-out polygons may repeat or touch vertices; those are split into
    simple even-odd pieces here so the exact rectangle checks stay reliable.
    """

    printable_polygon_mm: Polygon
    excluded_polygons_mm: tuple[Polygon, ...] = ()
    limiting_polygons_mm: tuple[Polygon, ...] = ()
    """Additional printer or tool boundaries. A print must fit inside each."""

    def __post_init__(self) -> None:
        if self.excluded_polygons_mm:
            object.__setattr__(
                self,
                "excluded_polygons_mm",
                tuple(
                    piece
                    for polygon in self.excluded_polygons_mm
                    for piece in _normalize_exclusion(polygon)
                ),
            )

    @property
    def boundaries(self) -> tuple[Polygon, ...]:
        """Return all printable boundaries, whose intersection is usable."""
        return (self.printable_polygon_mm, *self.limiting_polygons_mm)

    def contains(self, rectangle: Rectangle) -> bool:
        """Check whether the entire rectangle lies inside the printable region.

        The outer polygon may touch the rectangle. A keep-out zone may neither
        overlap nor touch it. Edge intersections account for concave cutouts.
        """
        if not all(
            contains_point(polygon, *corner)
            for polygon in self.boundaries
            for corner in rectangle.corners()
        ):
            return False
        # Checking only the corners misses a notch cutting into a rectangular footprint.
        inset = Rectangle(
            rectangle.min_x + 1e-6,
            rectangle.min_y + 1e-6,
            rectangle.max_x - 1e-6,
            rectangle.max_y - 1e-6,
        )
        if any(
            segment_touches_rectangle(a, b, inset)
            for polygon in self.boundaries
            for a, b in polygon_edges(polygon)
        ):
            return False
        return not any(
            touches_rectangle(polygon, rectangle) for polygon in self.excluded_polygons_mm
        )

    def working_area(self) -> Rectangle:
        """Find a usable rectangle for the K3D lane layout.

        Rectangular plates keep their original bounds. For other shapes, try
        several centers and grow a fitting rectangle at each center with
        binary search. Raise CalibrationError if no candidate is at least
        20 mm wide and deep. The search gives a conservative area, with no
        guarantee of a global optimum.
        """
        envelopes = tuple(bounds(polygon, 0) for polygon in self.boundaries)
        limits = Rectangle(
            max(bound.min_x for bound in envelopes),
            max(bound.min_y for bound in envelopes),
            min(bound.max_x for bound in envelopes),
            min(bound.max_y for bound in envelopes),
        )
        if min(limits.width_mm, limits.depth_mm) <= 0:
            raise CalibrationError("error.bed_fit")
        # Keep standard K3D coordinates on rectangular beds. On other shapes,
        # search for a conservative rectangle; typical examples are delta beds
        # and rectangular plates with an excluded purge or wipe zone.
        if self.contains(limits):
            return limits
        best_area_mm2, best_rectangle = 0, None
        for x_fraction in (0.5, 0.4, 0.6, 0.3, 0.7):
            for y_fraction in (0.5, 0.4, 0.6, 0.3, 0.7):
                center_x = limits.min_x + x_fraction * limits.width_mm
                center_y = limits.min_y + y_fraction * limits.depth_mm
                lower, upper = 0.0, 1.0
                for _ in range(22):
                    scale = (lower + upper) / 2
                    half_width = scale * limits.width_mm / 2
                    half_depth = scale * limits.depth_mm / 2
                    candidate = Rectangle(
                        center_x - half_width,
                        center_y - half_depth,
                        center_x + half_width,
                        center_y + half_depth,
                    )
                    if self.contains(candidate):
                        lower = scale
                        area_mm2 = candidate.width_mm * candidate.depth_mm
                        if area_mm2 > best_area_mm2:
                            best_area_mm2, best_rectangle = area_mm2, candidate
                    else:
                        upper = scale
        if best_rectangle is None or min(best_rectangle.width_mm, best_rectangle.depth_mm) < 20:
            raise CalibrationError("error.bed_fit")
        return best_rectangle
