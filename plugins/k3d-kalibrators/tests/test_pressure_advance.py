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

from tests.gcode import commands as gcode_commands
from tests.tower_case import TowerCase, invalid_setting


@pytest.mark.gcode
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


@pytest.mark.parametrize(
    ("step", "segments"),
    [(0.01, 11), (0.02, 6), (0.001, 101), (0.03, 5), (0.05, 3)],
)
def test_step_sets_segment_count_and_developer_perimeter_count_is_honoured(
    pa_values: Values,
    step: float,
    segments: int,
) -> None:
    requested_perimeters = 10
    settings = parameters.settings_and_bed(
        pa_values | {"pa_step": step, "perimeter_count": requested_perimeters},
    ).settings
    assert settings.pa_step == step
    assert (
        tower.sweep_segment_count(settings.pa_start, settings.pa_end, settings.pa_step) == segments
    )
    assert settings.perimeter_count == requested_perimeters


def test_developer_fields_keep_their_previous_defaults() -> None:
    fields = {field.key: field for field in parameters.FIELDS}
    expected = {
        "segment_height_mm": (3.0, "advanced"),
        "tower_width_mm": (40.0, "advanced"),
        "slow_line_length_mm": (2.0, "advanced"),
        "perimeter_count": (2, "advanced"),
    }
    for key, (default, group) in expected.items():
        assert fields[key].default == default
        assert fields[key].group == group
    assert fields["perimeter_count"].minimum == 1
    assert fields["perimeter_count"].maximum == 10


def test_rejects_too_few_segments(pa_values: Values) -> None:
    field = "pa_step"
    with pytest.raises(CalibrationError, match=r"error\.pa_min_segments") as rejected:
        parameters.settings_and_bed(pa_values | {field: 0.1})
    assert rejected.value.field == field


def test_pa_step_limits() -> None:
    fields = {field.key: field for field in parameters.FIELDS}
    assert fields["pa_step"].default == 0.01
    assert fields["pa_step"].minimum == 0.001
    assert fields["pa_step"].maximum == 0.2


def test_speed_difference_is_at_least_20_mm_s(pa_values: Values) -> None:
    values = dict(pa_values)
    slow_speed = "slow_speed_mm_s"
    values[slow_speed] = 81
    values["fast_speed_mm_s"] = 100
    with pytest.raises(CalibrationError) as rejected:
        parameters.settings_and_bed(values)
    assert rejected.value.key == "error.speed_difference"
    assert rejected.value.field == slow_speed
    assert rejected.value.values["minimum"] == 20
    values[slow_speed] = 80
    parameters.settings_and_bed(values)


@pytest.mark.gcode
def test_flow_goal_requires_20_speed_difference_and_reports_minimum_flow(
    pa: TowerCase[tower.Settings],
) -> None:
    start_flow, end_flow = 5, 20
    settings = replace(pa.settings, goal=tower.Goal.FLOW, goal_start=start_flow, goal_end=end_flow)
    with pytest.raises(CalibrationError) as rejected:
        tower.make_plan(settings, pa.bed)
    assert rejected.value.key == "error.flow_speed_delta"
    assert rejected.value.field == "flow_start_mm3_s"
    minimum_speed_delta_mm_s = 20
    assert rejected.value.values["minimum"] == minimum_speed_delta_mm_s
    required = rejected.value.values["flow"]
    assert required > start_flow
    pa.render(replace(settings, goal_start=required))


@pytest.mark.gcode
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


@pytest.mark.gcode
def test_smoothing_requires_klipper(
    pa: TowerCase[tower.Settings],
) -> None:
    sweep = ["0.02", "0.03", "0.04", "0.05"]
    smoothing = replace(
        pa.settings,
        goal=tower.Goal.SMOOTH_TIME,
        goal_start=float(sweep[0]),
        goal_end=float(sweep[-1]),
    )
    lines = [line for line in pa.render(smoothing).splitlines() if "SMOOTH_TIME=" in line]
    assert [line.split("=")[1] for line in lines[: len(sweep)]] == sweep
    with pytest.raises(CalibrationError) as rejected:
        pa.render(replace(smoothing, firmware="marlin"))
    assert rejected.value.field == "goal"


@pytest.mark.gcode
def test_acceleration_sweeps_the_four_faces_in_order(
    pa: TowerCase[tower.Settings],
) -> None:
    sweep = [1000, 4000, 7000, 10000]
    settings = replace(
        pa.settings,
        goal=tower.Goal.ACCELERATION,
        goal_start=sweep[0],
        goal_end=sweep[-1],
    )
    gcode = pa.render(settings)
    commands = [line.split()[1] for line in gcode.splitlines() if line.startswith("M204 S")]
    expected = [f"S{settings.acceleration_mm_s2:g}", *(f"S{value}" for value in sweep)]
    assert commands[: len(expected)] == expected


@pytest.mark.gcode
def test_flow_uses_rounded_feed_rates_and_deposition_multiplier(
    pa: TowerCase[tower.Settings],
) -> None:
    targets = (8, 16, 24, 32)
    flow_percent = 95
    settings = replace(
        pa.settings,
        goal=tower.Goal.FLOW,
        goal_start=targets[0],
        goal_end=targets[-1],
        flow_percent=flow_percent,
        acceleration_mm_s2=2000,
    )
    plan = tower.make_plan(settings, pa.bed)
    assert plan.layers_per_segment == 10
    cross_section = ((0.6 - 0.3) * 0.3 + pi * 0.3**2 / 4) * flow_percent / 100
    assert plan.tower_width_mm > settings.tower_width_mm
    gcode = pa.render(settings)
    assert "M221 S100" in gcode
    seconds_per_minute = 60
    for face, target in zip(plan.faces, targets, strict=True):
        feedrate = round(target * seconds_per_minute / cross_section, 3)
        assert f"F{feedrate:.3f}" in gcode
        assert face.fast_speed_mm_s == pytest.approx(feedrate / seconds_per_minute, abs=1e-8)
        assert face.commanded_flow_mm3_s == pytest.approx(
            feedrate / seconds_per_minute * cross_section,
            abs=5e-8,
        )
    with pytest.raises(CalibrationError) as rejected:
        pa.render(replace(settings, goal_start=2))
    assert rejected.value.field == "flow_start_mm3_s"


@pytest.mark.gcode
@pytest.mark.parametrize(("recovery_mm_s", "feedrate"), [(0, "1200.000"), (30, "1800.000")])
def test_zero_deretraction_inherits_retract_speed(
    pa: TowerCase[tower.Settings],
    recovery_mm_s: int,
    feedrate: str,
) -> None:
    length_mm = 1
    settings = replace(
        pa.settings,
        retract_length_mm=length_mm,
        retract_speed_mm_s=20,
        relative_extrusion=True,
    )
    gcode = pa.render(replace(settings, deretract_speed_mm_s=recovery_mm_s))
    assert f"G1 E-{length_mm:.5f} F1200.000" in gcode
    assert f"G1 E{length_mm:.5f} F{feedrate}" in gcode


@pytest.mark.gcode
def test_narrow_pa_sweep_is_distinct_at_firmware_precision(
    pa: TowerCase[tower.Settings],
) -> None:
    coefficients = [index / 10000 for index in range(20, 31)]
    start = coefficients[0]
    step = 0.0001
    settings = replace(
        pa.settings,
        firmware="marlin",
        pa_start=start,
        pa_end=coefficients[-1],
        pa_step=step,
    )
    prefix = "M900 K"
    commands = [line for line in pa.render(settings).splitlines() if line.startswith(prefix)]
    assert commands == [f"{prefix}{value:g}" for value in coefficients]
    tiny_start = 0.000001
    tiny = pa.render(replace(settings, pa_start=tiny_start, pa_end=0.000002))
    assert f"{prefix}{tiny_start:.6f}" in tiny
    resolution_step = 0.0000001
    with pytest.raises(CalibrationError, match=r"error\.pa_resolution"):
        pa.render(replace(settings, pa_end=0.002001, pa_step=resolution_step))
    constant = tower.make_plan(replace(settings, pa_end=start), pa.bed)
    assert {segment.coefficient for segment in constant.segments} == {start}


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
    x_limit = 90
    limits = tower.make_plan(pa.settings, pa.bed, axis_speed_limits_mm_s=(x_limit, 120))
    assert [min(face.fast_speed_mm_s, face.reachable_speed_mm_s) for face in limits.faces] == [
        x_limit,
        pa.settings.fast_speed_mm_s,
        x_limit,
        pa.settings.fast_speed_mm_s,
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


@pytest.mark.gcode
@pytest.mark.parametrize(
    ("changes", "field"),
    [
        invalid_setting("z_offset_mm", -0.2),
        ({"printable_height_mm": 30}, "pa_step"),
        invalid_setting("tower_width_mm", 220),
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


@pytest.mark.gcode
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
        pa_start=0.0,
        pa_end=0.099,
        pa_step=0.001,
        perimeter_count=10,
        printable_height_mm=0,
    )
    with patch.object(tower, "diagonal_zigzag") as zigzag:
        with pytest.raises(CalibrationError, match=r"error\.tower_budget") as error:
            tower.make_plan(settings, pa.bed)
        zigzag.assert_not_called()
    assert error.value.field == "pa_step"
    assert error.value.values["layers"] == 200_000


@pytest.mark.gcode
@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        (0.0, 0.2, [0.0, 0.03, 0.06, 0.09, 0.12, 0.15, 0.18, 0.2]),
        (0.2, 0.0, [0.2, 0.17, 0.14, 0.11, 0.08, 0.05, 0.02, 0.0]),
    ],
    ids=["ascending", "descending"],
)
def test_exact_pa_steps_append_the_endpoint(
    pa: TowerCase[tower.Settings],
    start: float,
    end: float,
    expected: list[float],
) -> None:
    settings = replace(pa.settings, pa_start=start, pa_end=end, pa_step=0.03)
    plan = tower.make_plan(settings, pa.bed)
    assert [segment.coefficient for segment in plan.segments] == pytest.approx(expected)


@pytest.mark.gcode
def test_body_leaves_machine_start_and_end_to_the_slicer(
    pa: TowerCase[tower.Settings],
) -> None:
    plan = tower.make_plan(pa.settings, pa.bed)
    body = renderer.render_body(pa.settings, plan, tool_index=0)
    calibration = gcode_commands(body)
    start = pa.settings.start_gcode.splitlines()[0]
    end = pa.settings.end_gcode
    assert start not in calibration
    assert end not in calibration
    assert "; generated by K3D PA Calibrator" in body
    assert calibration.index("G21") < calibration.index("SET_PRESSURE_ADVANCE ADVANCE=0.1")
    full = gcode_commands(pa.render(pa.settings))
    assert full.index(start) < full.index("SET_PRESSURE_ADVANCE ADVANCE=0.1") < full.index(end)


@pytest.mark.parametrize(
    ("goal", "low", "high", "suffix"),
    [
        (tower.Goal.NONE, None, None, ""),
        (tower.Goal.ACCELERATION, 500, 2000, "accel"),
        (tower.Goal.FLOW, 5, 25, "flowrate"),
        (tower.Goal.SMOOTH_TIME, 0.02, 0.05, "smoothing"),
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
    goal_range = f"_{suffix}_{low}-{high}" if suffix else ""
    assert pa_model_name(settings) == f"k3d_pa_0-0.1_d0.01{goal_range}.3mf"


def test_placeholder_name_uses_the_entered_step(
    pa: TowerCase[tower.Settings],
) -> None:
    settings = replace(pa.settings, pa_start=0.0, pa_end=0.2, pa_step=0.03)
    assert pa_model_name(settings) == "k3d_pa_0-0.2_d0.03.3mf"
