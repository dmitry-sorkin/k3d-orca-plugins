"""Check the Pressure Advance tower and its firmware commands."""

from dataclasses import replace
from math import cos, pi, sin
from typing import Any
from unittest.mock import patch

import pytest
from k3d_kalibrators.common.errors import CalibrationError
from k3d_kalibrators.common.forms import Values
from k3d_kalibrators.common.geometry import Bed, bounds
from k3d_kalibrators.pressure_advance import parameters
from k3d_kalibrators.pressure_advance.domain import calibration as tower
from k3d_kalibrators.pressure_advance.gcode import renderer
from k3d_kalibrators.pressure_advance.ui.controller import pa_model_name

from tests.tower_case import TowerCase


def test_baseline_has_eleven_segments_and_four_slow_lengths(
    pa: TowerCase[tower.Settings],
) -> None:
    plan = tower.make_plan(pa.settings, pa.bed)
    assert plan.center == (110, 110)
    assert plan.layers_per_segment == 15
    assert [face.name for face in plan.faces] == [
        "rear",
        "right",
        "front",
        "left",
    ]
    assert [face.slow_length_mm for face in plan.faces] == [2, 4, 8, 16]
    assert [segment.coefficient for segment in plan.segments] == [i / 100 for i in range(11)]
    assert plan.segments[0].first_z_mm == pytest.approx(0.4, abs=5e-8)
    assert plan.segments[-1].first_z_mm == pytest.approx(30.2, abs=5e-8)
    gcode = pa.render(pa.settings)
    assert gcode.count("; CHANGE_LAYER") == 165
    assert gcode.count("SET_PRESSURE_ADVANCE ADVANCE=") == 11
    assert "; Z_HEIGHT: 30.200\n; LAYER_HEIGHT: 0.200\nSET_PRESSURE_ADVANCE ADVANCE=0.1" in gcode
    assert "; FEATURE: Outer wall" in gcode


@pytest.mark.parametrize(("step", "segments"), [(0.01, 11), (0.02, 6), (0.001, 101), (0.05, 3)])
def test_step_sets_segment_count_but_perimeters_stay_fixed(
    pa_values: Values,
    step: float,
    segments: int,
) -> None:
    settings = parameters.settings_and_bed(
        pa_values | {"pa_step": step, "perimeter_count": 10},
    ).settings
    assert settings.segment_count == segments
    assert settings.perimeter_count == 2


def test_rejects_too_few_segments(pa_values: Values) -> None:
    with pytest.raises(CalibrationError, match=r"error\.pa_min_segments") as rejected:
        parameters.settings_and_bed(pa_values | {"pa_step": 0.1})
    assert rejected.value.field == "pa_step"


def test_pa_step_fields_use_profile_acceleration_and_keep_both_speeds() -> None:
    fields = {field.key: field for field in parameters.FIELDS}
    assert "segment_count" not in fields
    assert "perimeter_count" not in fields
    assert fields["pa_step"].default == 0.01
    assert fields["pa_step"].minimum == 0.001
    assert fields["pa_step"].maximum == 0.2
    assert fields["acceleration_mm_s2"].group == "printer"
    assert not fields["fast_speed_mm_s"].when
    assert not fields["slow_speed_mm_s"].when
    assert fields["smooth_time_s"].when == ()
    assert fields["goal"].default == "none"
    keys = [field.key for field in parameters.FIELDS]
    assert keys.index("goal") > keys.index("smooth_time_s")
    for key in ("smooth_start_s", "acceleration_start_mm_s2", "flow_start_mm3_s"):
        assert keys.index(key) > keys.index("goal")


def test_speed_difference_is_at_least_20_mm_s(pa_values: Values) -> None:
    values = dict(pa_values)
    values["slow_speed_mm_s"] = 81
    values["fast_speed_mm_s"] = 100
    with pytest.raises(CalibrationError) as rejected:
        parameters.settings_and_bed(values)
    assert rejected.value.key == "error.speed_difference"
    assert rejected.value.field == "slow_speed_mm_s"
    assert rejected.value.values["minimum"] == 20
    values["slow_speed_mm_s"] = 80
    parameters.settings_and_bed(values)


def test_flow_goal_requires_20_speed_difference_and_reports_minimum_flow(
    pa: TowerCase[tower.Settings],
) -> None:
    settings = replace(pa.settings, goal=tower.Goal.FLOW, goal_start=5, goal_end=20)
    with pytest.raises(CalibrationError) as rejected:
        tower.make_plan(settings, pa.bed)
    assert rejected.value.key == "error.flow_speed_delta"
    assert rejected.value.field == "flow_start_mm3_s"
    assert rejected.value.values["minimum"] == 20
    required = rejected.value.values["flow"]
    assert required > 5
    pa.render(replace(settings, goal_start=required))


@pytest.mark.parametrize(
    ("firmware", "command"),
    [
        ("marlin", "M900 K0.1"),
        ("klipper", "SET_PRESSURE_ADVANCE ADVANCE=0.1"),
        ("rrf", "M572 D0 S0.1"),
    ],
)
def test_firmware_commands(
    pa: TowerCase[tower.Settings],
    firmware: str,
    command: str,
) -> None:
    assert command in pa.render(replace(pa.settings, firmware=firmware))


def test_smoothing_requires_klipper(
    pa: TowerCase[tower.Settings],
) -> None:
    smoothing = replace(
        pa.settings,
        goal=tower.Goal.SMOOTH_TIME,
        goal_start=0.02,
        goal_end=0.05,
    )
    lines = [line for line in pa.render(smoothing).splitlines() if "SMOOTH_TIME=" in line]
    assert [line.split("=")[1] for line in lines[:4]] == [
        "0.02",
        "0.03",
        "0.04",
        "0.05",
    ]
    with pytest.raises(CalibrationError) as rejected:
        pa.render(replace(smoothing, firmware="marlin"))
    assert rejected.value.field == "goal"


def test_acceleration_sweeps_the_four_faces_in_order(
    pa: TowerCase[tower.Settings],
) -> None:
    settings = replace(
        pa.settings,
        goal=tower.Goal.ACCELERATION,
        goal_start=1000,
        goal_end=10000,
    )
    gcode = pa.render(settings)
    commands = [line.split()[1] for line in gcode.splitlines() if line.startswith("M204 S")]
    assert commands[:5] == [
        "S5000",
        "S1000",
        "S4000",
        "S7000",
        "S10000",
    ]


def test_flow_uses_rounded_feed_rates_and_deposition_multiplier(
    pa: TowerCase[tower.Settings],
) -> None:
    settings = replace(
        pa.settings,
        goal=tower.Goal.FLOW,
        goal_start=8,
        goal_end=32,
        flow_percent=95,
        acceleration_mm_s2=2000,
    )
    plan = tower.make_plan(settings, pa.bed)
    assert plan.layers_per_segment == 10
    cross_section = ((0.6 - 0.3) * 0.3 + pi * 0.3**2 / 4) * 0.95
    for face, target in zip(plan.faces, (8, 16, 24, 32), strict=True):
        assert face.fast_speed_mm_s == pytest.approx((target / cross_section), abs=0.00001)
        assert face.commanded_flow_mm3_s == pytest.approx(
            (face.fast_speed_mm_s * cross_section),
            abs=5e-8,
        )
    assert plan.tower_width_mm > settings.tower_width_mm
    gcode = pa.render(settings)
    assert "M221 S100" in gcode
    assert f"F{plan.faces[0].fast_speed_mm_s * 60:.3f}" in gcode
    with pytest.raises(CalibrationError) as rejected:
        pa.render(replace(settings, goal_start=2))
    assert rejected.value.field == "flow_start_mm3_s"


@pytest.mark.parametrize(("recovery_mm_s", "feedrate"), [(0, "1200.000"), (30, "1800.000")])
def test_zero_deretraction_inherits_retract_speed(
    pa: TowerCase[tower.Settings],
    recovery_mm_s: int,
    feedrate: str,
) -> None:
    settings = replace(
        pa.settings,
        retract_length_mm=1,
        retract_speed_mm_s=20,
        relative_extrusion=True,
    )
    gcode = pa.render(replace(settings, deretract_speed_mm_s=recovery_mm_s))
    assert "G1 E-1.00000 F1200.000" in gcode
    assert f"G1 E1.00000 F{feedrate}" in gcode


def test_narrow_pa_sweep_is_distinct_at_firmware_precision(
    pa: TowerCase[tower.Settings],
) -> None:
    settings = replace(pa.settings, firmware="marlin", pa_start=0.002, pa_end=0.003)
    commands = [line for line in pa.render(settings).splitlines() if line.startswith("M900 K")]
    assert commands == [f"M900 K{index / 10000:g}" for index in range(20, 31)]
    tiny = pa.render(replace(settings, pa_start=0.000001, pa_end=0.000002, segment_count=2))
    assert "M900 K0.000001" in tiny
    with pytest.raises(CalibrationError, match=r"error\.pa_resolution"):
        pa.render(replace(settings, pa_end=0.002001))
    constant = tower.make_plan(replace(settings, pa_end=0.002), pa.bed)
    assert {segment.coefficient for segment in constant.segments} == {0.002}


def test_estimates_speed_on_fast_portions_and_limits_flow_derived_speed(
    pa: TowerCase[tower.Settings],
) -> None:
    short_tower = replace(
        pa.settings,
        tower_width_mm=20,
        slow_speed_mm_s=5,
        fast_speed_mm_s=1000,
        acceleration_mm_s2=500,
    )
    plan = tower.make_plan(short_tower, pa.bed)
    assert all(face.reachable_speed_mm_s < 100 for face in plan.faces)
    limits = tower.make_plan(pa.settings, pa.bed, axis_speed_limits_mm_s=(90, 120))
    assert [min(face.fast_speed_mm_s, face.reachable_speed_mm_s) for face in limits.faces] == [
        90,
        100,
        90,
        100,
    ]
    with pytest.raises(CalibrationError, match=r"error\.flow_speed_limit"):
        tower.make_plan(
            replace(
                pa.settings,
                goal=tower.Goal.FLOW,
                goal_start=160,
                goal_end=180,
                acceleration_mm_s2=50000,
            ),
            pa.bed,
        )


def test_purge_and_raft_fit_centered_bed(pa: TowerCase[tower.Settings]) -> None:
    centered_bed = Bed(
        tuple((105 * cos(index * pi / 16), 105 * sin(index * pi / 16)) for index in range(32)),
    )
    plan = tower.make_plan(pa.settings, centered_bed)
    assert plan.center == (0, 0)
    assert centered_bed.contains(plan.envelope)
    assert all(
        centered_bed.contains(bounds(path, width / 2))
        for path, width in (
            (plan.raft_outline + plan.raft_fill, plan.raft_line_width_mm),
            (plan.purge_path, plan.purge_line_width_mm),
        )
    )


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"z_offset_mm": -0.2}, "z_offset_mm"),
        ({"printable_height_mm": 30}, "pa_step"),
        ({"tower_width_mm": 220}, "tower_width_mm"),
    ],
)
def test_rejects_out_of_bounds_tower(
    pa: TowerCase[tower.Settings],
    changes: dict[str, Any],
    field: str,
) -> None:
    with pytest.raises(CalibrationError) as rejected:
        pa.render(replace(pa.settings, **changes))
    assert rejected.value.field == field


def test_rejects_rounded_zero_z(
    pa: TowerCase[tower.Settings],
) -> None:
    with pytest.raises(CalibrationError, match=r"error\.motion_zero_z"):
        pa.render(replace(pa.settings, z_offset_mm=-0.1999))


def test_rejects_an_oversized_tower_before_building_its_paths(
    pa: TowerCase[tower.Settings],
) -> None:
    settings = replace(
        pa.settings,
        nozzle_diameter_mm=0.1,
        segment_height_mm=100,
        segment_count=100,
        perimeter_count=10,
        printable_height_mm=0,
    )
    with patch.object(tower, "diagonal_zigzag") as zigzag:
        with pytest.raises(CalibrationError, match=r"error\.tower_budget") as error:
            tower.make_plan(settings, pa.bed)
        zigzag.assert_not_called()
    assert error.value.field == "pa_step"
    assert error.value.values["layers"] == 200_000


def test_body_leaves_machine_start_and_end_to_the_slicer(
    pa: TowerCase[tower.Settings],
) -> None:
    plan = tower.make_plan(pa.settings, pa.bed)
    body = renderer.render_body(pa.settings, plan, tool_index=0)
    assert "G28" not in body
    assert "M104 S0" not in body
    assert "; generated by K3D PA Calibrator" in body
    assert "SET_PRESSURE_ADVANCE ADVANCE=0.1" in body
    assert "G21 ; Use millimeters" in body
    assert body.index("G21 ;") < body.index("SET_PRESSURE_ADVANCE ADVANCE=0.1")
    full = pa.render(pa.settings)
    assert "G28" in full
    assert "M104 S0" in full
    assert full.index("G28") > body.index("; generated by K3D PA Calibrator")


@pytest.mark.parametrize(
    ("goal", "low", "high", "suffix"),
    [
        (tower.Goal.NONE, None, None, ""),
        (tower.Goal.ACCELERATION, 500, 2000, "_accel_500-2000"),
        (tower.Goal.FLOW, 5, 25, "_flowrate_5-25"),
        (tower.Goal.SMOOTH_TIME, 0.02, 0.05, "_smoothing_0.02-0.05"),
    ],
)
def test_placeholder_name(
    pa: TowerCase[tower.Settings],
    goal: tower.Goal,
    low: float | None,
    high: float | None,
    suffix: str,
) -> None:
    settings = replace(pa.settings, goal=goal, goal_start=low, goal_end=high)
    assert pa_model_name(settings) == f"k3d_pa_0-0.1_d0.01{suffix}.3mf"
