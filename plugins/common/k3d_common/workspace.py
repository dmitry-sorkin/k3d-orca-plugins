"""Validate the exact XYZ endpoints and segments emitted by a calibrator."""

from dataclasses import dataclass
from math import inf

from .errors import CalibrationError
from .geometry import (
    Bed,
    Point,
    Polygon,
    bounds,
    contains_point,
    contains_segment,
    polygon_edges,
    segment_crossings,
    touches_rectangle,
)

Position = tuple[float | None, float | None, float | None]
"""Absolute XYZ coordinates in mm, with unknown axes during initial positioning."""


@dataclass(frozen=True)
class CollisionVolume:
    """An Orca toolhead keep-out polygon over a closed Z interval in mm."""

    polygon_mm: Polygon
    minimum_z_mm: float = 0.0
    maximum_z_mm: float = inf

    def touches(
        self,
        start_xy: Point,
        end_xy: Point,
        start_z: float | None,
        end_z: float,
        radius_mm: float,
    ) -> bool:
        """Check the part of the segment inside the volume's height interval.

        Unknown starting Z is treated conservatively. Extrusion uses the
        segment's expanded footprint and travel uses its exact centerline.
        """
        if start_z is None or start_z == end_z:
            if start_z is not None and not self.minimum_z_mm <= end_z <= self.maximum_z_mm:
                return False
        else:
            delta_z = end_z - start_z
            fractions = sorted(
                ((self.minimum_z_mm - start_z) / delta_z, (self.maximum_z_mm - start_z) / delta_z),
            )
            low, high = max(0.0, fractions[0]), min(1.0, fractions[1])
            if low > high:
                return False
            dx, dy = end_xy[0] - start_xy[0], end_xy[1] - start_xy[1]
            start_xy, end_xy = (
                (start_xy[0] + dx * fraction, start_xy[1] + dy * fraction)
                for fraction in (low, high)
            )
        if radius_mm:
            return touches_rectangle(self.polygon_mm, bounds((start_xy, end_xy), radius_mm))
        return (
            contains_point(self.polygon_mm, *start_xy)
            or contains_point(self.polygon_mm, *end_xy)
            or any(
                segment_crossings(start_xy, end_xy, *edge)
                for edge in polygon_edges(self.polygon_mm)
            )
        )


@dataclass(frozen=True)
class Workspace:
    """Enforce the active bed, height and collision limits for generated moves.

    The start and end machine templates have their own positioning and are
    outside this validator. After the start template the first commanded XY
    destination is known, but the segment leading to it may start anywhere.
    """

    bed: Bed
    maximum_z_mm: float = inf
    collision_volumes: tuple[CollisionVolume, ...] = ()

    def validate_move(self, start: Position, end: Position, *, bead_radius_mm: float = 0.0) -> None:
        """Raise a localized error before a segment can be written outside the work area."""
        x, y, z = end
        if z is not None and z > self.maximum_z_mm:
            raise CalibrationError("error.motion_max_z", z=z, limit=self.maximum_z_mm)
        if x is None or y is None:
            return
        end_xy = (x, y)
        start_xy = end_xy if start[0] is None or start[1] is None else (start[0], start[1])
        if bead_radius_mm:
            inside = self.bed.contains(bounds((start_xy, end_xy), bead_radius_mm))
        else:
            inside = all(
                contains_segment(polygon, start_xy, end_xy) for polygon in self.bed.boundaries
            )
        if not inside:
            raise CalibrationError("error.motion_xy", x=x, y=y)
        # If the initial Z is unknown, consider volumes at any reachable Z.
        if any(
            volume.touches(start_xy, end_xy, start[2], z if z is not None else 0.0, bead_radius_mm)
            for volume in self.collision_volumes
        ):
            raise CalibrationError(
                "error.motion_collision",
                x=x,
                y=y,
                z=z if z is not None else "?",
            )
