"""Extrusion cross-sections shared by the K3D calibration methods."""

from dataclasses import dataclass
from math import pi

from .compat import override


@dataclass(frozen=True)
class Bead:
    """An extruded track with nominal width, layer height, and commanded XY speed."""

    width_mm: float
    height_mm: float
    speed_mm_s: float

    @property
    def area_mm2(self) -> float:
        # A flat central strip flanked by two semicircles.
        """Return the cross-section of a flat strip with semicircular sides."""
        return (self.width_mm - self.height_mm) * self.height_mm + pi * self.height_mm**2 / 4


@dataclass(frozen=True)
class RectangularBead(Bead):
    """Use the rectangular K3D approximation, with an optional deposition factor."""

    deposition_factor: float = 1.0

    @property
    @override
    def area_mm2(self) -> float:
        """Return commanded filament volume per millimeter of XY motion."""
        return self.width_mm * self.height_mm * self.deposition_factor


def filament_area_mm2(diameter_mm: float) -> float:
    """Return the circular cross-section of the raw filament in mm²."""
    return pi * diameter_mm**2 / 4
