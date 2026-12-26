"""Behavior at numeric boundaries, exercised through the installed package."""

from dataclasses import dataclass
from math import hypot, pi

import pytest
from hypothesis import given
from hypothesis import strategies as st
from k3d_kalibrators.accuracy.calculation import Correction
from k3d_kalibrators.accuracy.integration.project import (
    ProjectError,
    receipt_entry,
    same_scale,
    scale_transform,
)
from k3d_kalibrators.common.errors import CalibrationError
from k3d_kalibrators.common.extrusion import Bead
from k3d_kalibrators.common.forms import Field, parse_field, polygon
from k3d_kalibrators.common.geometry import Bed, Rectangle, bounds
from k3d_kalibrators.common.motion import MotionWriter, commanded_speed_mm_s, feedrate_word
from k3d_kalibrators.common.orca_workspace import collision_volumes, workspace_from_config
from k3d_kalibrators.pressure_advance.domain.calibration import steps


@dataclass(frozen=True)
class Printer:
    relative_extrusion: bool
    filament_diameter_mm: float = 1.75


@pytest.mark.gcode
@given(speed=st.floats(0.01, 1000, allow_nan=False))
def test_feedrate_round_trip(speed: float) -> None:
    assert feedrate_word(speed) == f"F{speed * 60:.3f}"
    assert commanded_speed_mm_s(speed) == pytest.approx(speed, abs=0.000501 / 60)


@pytest.mark.gcode
@given(
    x=st.integers(1, 200),
    y=st.integers(1, 200),
    flow=st.integers(25, 150),
    relative=st.booleans(),
)
def test_deposition_conserves_volume(
    x: int,
    y: int,
    flow: int,
    relative: bool,
) -> None:
    printer = Printer(relative)
    factor = flow / 100
    width, height, speed = 0.45, 0.2, 30
    writer = MotionWriter([], printer, deposition_factor=factor)
    writer.move(x=0, y=0, z=height, speed_mm_s=50)
    bead = Bead(width, height, speed)
    cross_section = (width - height) * height + pi * (height / 2) ** 2
    for count, (end_x, end_y) in enumerate(((x, y), (0, 0)), start=1):
        writer.move(x=end_x, y=end_y, speed_mm_s=speed, bead=bead)
        filament_mm = float(writer.lines[-1].split(" E")[1].split()[0])
        deposited = hypot(x, y) * cross_section * factor
        assert filament_mm * pi * (printer.filament_diameter_mm / 2) ** 2 == pytest.approx(
            deposited * (1 if relative else count),
            abs=0.000013,
        )


@given(low=st.integers(0, 1000), high=st.integers(0, 1000), count=st.integers(2, 80))
def test_pressure_steps_include_sorted_endpoints(
    low: int,
    high: int,
    count: int,
) -> None:
    start, end = low / 1000, high / 1000
    series = steps(start, end, count, 6)
    assert len(series) == count
    assert tuple(sorted(series)) == series
    assert (series[0], series[-1]) == (min(start, end), max(start, end))


@given(width=st.integers(10, 500), depth=st.integers(10, 500), padding=st.integers(1, 4))
def test_bed_contains_inner_but_not_expanded_footprint(
    width: int,
    depth: int,
    padding: int,
) -> None:
    rectangle = Rectangle(0, 0, width, depth)
    bed = Bed(rectangle.corners())
    assert bed.contains(Rectangle(padding, padding, width - padding, depth - padding))
    assert not bed.contains(bounds(rectangle.corners(), padding))


@pytest.mark.gcode
@pytest.mark.parametrize(
    "invalid",
    [
        float("inf"),
        float("-inf"),
        float("nan"),
    ],
)
def test_bad_moves_never_advance_the_writer(invalid: float) -> None:
    writer = MotionWriter([], Printer(False))
    with pytest.raises(CalibrationError, match=r"error\.motion_coordinate"):
        writer.move(x=1, y=2, speed_mm_s=20, bead=Bead(0.45, 0.2, 20))
    with pytest.raises(CalibrationError, match=r"error\.motion_coordinate"):
        writer.move(z=invalid, speed_mm_s=20)
    assert writer.position_xyz_mm == writer.commanded_xyz_mm == (None, None, None)
    assert writer.extruder_position_mm == 0
    assert not writer.lines


@pytest.mark.parametrize(
    "points",
    [
        [],
        [
            [0, 0],
            [1],
            [2, 2],
        ],
        [
            [0, 0],
            [1, float("nan")],
            [2, 2],
        ],
        [
            [0, 0],
            [1, 1],
            [0, 0],
        ],
        [
            [0, 0],
            [1, 1],
            [2, 2],
        ],
        [
            [0, 0],
            [1, 2],
            [0, 2],
            [2, 0],
        ],
    ],
)
def test_bad_bed_boundaries(points: list[list[float]]) -> None:
    with pytest.raises(ValueError):
        polygon(points)


@pytest.mark.parametrize(
    ("key", "kind", "value"),
    [
        ("firmware", "choice", "unknown"),
        ("mode", "choice", "unknown"),
        ("enable", "boolean", 1),
        ("volume", "polygons", [[]] * 33),
        ("start_gcode", "code", "; comment"),
        ("end_gcode", "code", "G1\x00"),
        ("distance", "number", None),
        ("height", "number", "nan"),
    ],
)
def test_form_rejects_malformed_input(
    key: str,
    kind: str,
    value: str | int | list[list[int]] | None,
) -> None:
    with pytest.raises(CalibrationError) as failure:
        parse_field(Field(key, "test", kind), value)
    assert failure.value.field == key


def test_collision_ranges_are_clipped_or_rejected() -> None:
    area = "0x0,20x0,20x20,0x20"
    height, offset = 20, (0, 0)
    assert collision_volumes(area + ";30..", height, offset) == ()
    with pytest.raises(ValueError, match="Invalid collision height"):
        collision_volumes(area + ";5..3", height, offset)
    bed = Bed(Rectangle(0, 0, 200, 200).corners())
    config = {"bed_exclude_volume_mode": "per_extruder", "extruder_bed_exclude_volumes": area}
    assert len(workspace_from_config(bed, height, config, 0).collision_volumes) == 1
    assert workspace_from_config(bed, height, config, 1).collision_volumes == ()
    with pytest.raises(CalibrationError, match="orca_geometry"):
        workspace_from_config(
            bed,
            height,
            {"bed_exclude_volume_mode": "invalid", "bed_exclude_volumes": area},
            0,
        )


def test_receipts_require_unambiguous_position_and_valid_scale() -> None:
    transform = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 30.0, 40.0, 1.0)
    name = "test"
    entry = {"name": name, "transform": transform}
    position = transform[9:]
    assert receipt_entry([entry], name, position) == entry
    assert receipt_entry([entry, entry], name, position) is None
    assert receipt_entry([entry], name, position[:2]) is None
    assert not same_scale((1, 1), (1, 1, 1))
    with pytest.raises(ProjectError, match="transform"):
        scale_transform(transform, Correction(0, 1, 0))
    with pytest.raises(ProjectError, match="rotation"):
        scale_transform((1.0, 1.0, *transform[2:]), Correction(1, 1, 0))
