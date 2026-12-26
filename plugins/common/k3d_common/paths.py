"""Plan the shared K3D zigzag infill in absolute printer XY."""

from dataclasses import dataclass
from math import sqrt

from .geometry import Point


@dataclass(frozen=True)
class Infill:
    points: tuple[Point, ...]
    line_width_mm: float


def diagonal_zigzag(center: Point, side_mm: float, nominal_width_mm: float) -> Infill:
    """Return a zigzag and its actual spacing perpendicular to the lines.

    Sample an odd number of points on each edge at an interval derived
    from the nominal bead width, then alternate between opposite sides.
    Measure the side between the outermost line centers. Raise ValueError
    if the square cannot accommodate three points per edge.
    """
    count = int(side_mm / (nominal_width_mm * sqrt(2)))
    count -= (count - 1) % 2
    if count < 3:
        raise ValueError("The square is too small for a diagonal zigzag.")
    spacing_mm = side_mm / (count - 1)
    min_x, min_y = center[0] - side_mm / 2, center[1] - side_mm / 2
    max_x, max_y = center[0] + side_mm / 2, center[1] + side_mm / 2
    ring = (
        [(min_x + spacing_mm * index, max_y) for index in range(count)]
        + [(max_x, max_y - spacing_mm * index) for index in range(1, count)]
        + [(max_x - spacing_mm * index, min_y) for index in range(1, count)]
        + [(min_x, min_y + spacing_mm * index) for index in range(1, count - 1)]
    )
    path = [
        ring[0],
        ring[-1],
        ring[1],
        ring[2],
    ]
    for offset in range(4, len(ring), 4):
        half = offset // 2
        path.extend((ring[-half], ring[-half - 1], ring[half + 1], ring[half + 2]))
    return Infill(tuple(path), spacing_mm / sqrt(2))
