"""Expose the shared geometry API to existing Max Flowrate callers."""

from ...common.geometry import (
    Bed,
    Point,
    Polygon,
    Rectangle,
    contains_point,
    polygon_edges,
    segment_touches_rectangle,
)

__all__ = [
    "Bed",
    "Point",
    "Polygon",
    "Rectangle",
    "contains_point",
    "polygon_edges",
    "segment_touches_rectangle",
]
