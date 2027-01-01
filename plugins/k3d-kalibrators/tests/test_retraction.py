"""Check tower order, profile overrides and the retraction sweep."""

import re
from dataclasses import replace
from typing import Any
from unittest.mock import Mock, patch

import pytest
from k3d_kalibrators.common.errors import CalibrationError
from k3d_kalibrators.retraction import parameters
from k3d_kalibrators.retraction.domain import calibration as tower
from k3d_kalibrators.retraction.integration import orca_settings as integration
from k3d_kalibrators.retraction.ui.controller import CATALOGS

from tests.tower_case import TowerCase, invalid_setting


@pytest.mark.gcode
@pytest.mark.parametrize(
    ("hard_mode", "order"),
    [(False, [True, False, True, False]), (True, [True] * 4)],
    ids=["normal", "hard"],
)
def test_web_rafts_and_tower_order(
    retraction: TowerCase[tower.Settings],
    hard_mode: bool,
    order: list[bool],
) -> None:
    settings = replace(retraction.settings, hard_mode=hard_mode)
    plan = tower.make_plan(settings, retraction.bed)
    assert plan.purge == ((52.5, 92.5), (182.5, 92.5), (182.5, 93.1), (52.5, 93.1))
    assert plan.left_tower.raft[0][0] == pytest.approx(52.8, abs=5e-8)
    assert plan.right_tower.raft[0][0] == pytest.approx(152.8, abs=5e-8)
    assert plan.layers_per_segment == 12
    walls = list(plan.wall_layers(settings))
    assert len(walls) == 107
    assert [layer.tower_paths[0][0][0][0] > 117.5 for layer in walls[: len(order)]] == order
    first_tower = plan.right_tower if settings.hard_mode else plan.left_tower
    assert walls[11].tower_paths[0] == first_tower.separator_perimeters
    assert walls[11].z_mm == 3.25
    assert walls[-1].z_mm == 27
    assert retraction.render(settings).count("; CHANGE_LAYER") == 108


@pytest.mark.gcode
def test_custom_tower_and_raft_widths_change_layout(
    retraction: TowerCase[tower.Settings],
) -> None:
    tower_width_mm = 20.0
    raft_width_mm = 40.0
    purge_gap_mm = 10.0
    settings = replace(
        retraction.settings,
        tower_width_mm=tower_width_mm,
        raft_width_mm=raft_width_mm,
    )
    plan = tower.make_plan(settings, retraction.bed)
    working_area = retraction.bed.working_area()
    center_x = (working_area.min_x + working_area.max_x) / 2
    center_y = (working_area.min_y + working_area.max_y) / 2
    raft_half_mm = raft_width_mm / 2

    def span(path: tower.Path) -> float:
        xs = [x for x, _ in path]
        return max(xs) - min(xs)

    assert span(plan.left_tower.raft) == pytest.approx(
        raft_width_mm - settings.first_layer_line_width_mm,
    )
    assert span(plan.left_tower.perimeters[1]) == pytest.approx(
        tower_width_mm - 0.5 * settings.outer_wall_line_width_mm,
    )
    left_x = center_x - settings.tower_spacing_mm / 2
    right_x = center_x + settings.tower_spacing_mm / 2
    purge_y = center_y - raft_half_mm - purge_gap_mm
    assert plan.purge == (
        (left_x - raft_half_mm, purge_y),
        (right_x + raft_half_mm, purge_y),
        (right_x + raft_half_mm, purge_y + settings.first_layer_line_width_mm),
        (left_x - raft_half_mm, purge_y + settings.first_layer_line_width_mm),
    )


def test_default_length_step_is_tenth_of_a_millimeter() -> None:
    fields = {field.key: field for field in parameters.FIELDS}
    assert fields["retract_length_step_mm"].default == 0.1


@pytest.mark.parametrize(
    ("changes", "segments"),
    [
        ({}, 9),
        ({"retract_length_step_mm": 0.1}, 9),
        (
            {
                "retract_length_bottom_mm": 1.0,
                "retract_length_top_mm": 1.0,
                "retract_speed_bottom_mm_s": 20.0,
                "retract_speed_top_mm_s": 80.0,
                "retract_speed_step_mm_s": 5.0,
            },
            13,
        ),
        (
            {
                "retract_speed_bottom_mm_s": 20.0,
                "retract_speed_top_mm_s": 80.0,
                "retract_speed_step_mm_s": 8.0,
            },
            9,
        ),
        ({"retract_speed_step_mm_s": 0.001}, 9),
        (
            {
                "retract_length_bottom_mm": 1.0,
                "retract_length_top_mm": 1.0,
                "retract_length_step_mm": 0.001,
                "retract_speed_bottom_mm_s": 20.0,
                "retract_speed_top_mm_s": 60.0,
                "retract_speed_step_mm_s": 10.0,
            },
            5,
        ),
    ],
    ids=[
        "defaults",
        "length-step",
        "speed-step",
        "both-ranges-aligned",
        "constant-speed-ignores-step",
        "constant-length-ignores-step",
    ],
)
def test_steps_derive_segment_count(
    retraction: TowerCase[tower.Settings],
    changes: dict[str, Any],
    segments: int,
) -> None:
    settings = replace(retraction.settings, **changes)
    plan = tower.make_plan(settings, retraction.bed)
    assert len(plan.segments) == segments


def test_constant_length_and_speed_require_a_sweep(
    retraction: TowerCase[tower.Settings],
) -> None:
    settings = replace(
        retraction.settings,
        retract_length_bottom_mm=1.0,
        retract_length_top_mm=1.0,
        retract_speed_bottom_mm_s=30.0,
        retract_speed_top_mm_s=30.0,
    )
    with pytest.raises(CalibrationError, match=r"error\.no_sweep"):
        tower.make_plan(settings, retraction.bed)


def test_mismatched_length_and_speed_step_counts_are_rejected(
    retraction: TowerCase[tower.Settings],
) -> None:
    settings = replace(
        retraction.settings,
        retract_speed_bottom_mm_s=20.0,
        retract_speed_top_mm_s=80.0,
        retract_speed_step_mm_s=5.0,
    )
    with pytest.raises(CalibrationError, match=r"error\.step_mismatch") as rejected:
        tower.make_plan(settings, retraction.bed)
    assert rejected.value.values == {"length_count": 9, "speed_count": 13}


@pytest.mark.gcode
def test_exact_steps_append_top_endpoints_for_length_and_speed(
    retraction: TowerCase[tower.Settings],
) -> None:
    length_bottom_mm, length_top_mm, length_step_mm = 0.0, 0.2, 0.03
    speed_bottom_mm_s, speed_top_mm_s, speed_step_mm_s = 20.0, 80.0, 9.0
    settings = replace(
        retraction.settings,
        retract_length_bottom_mm=length_bottom_mm,
        retract_length_top_mm=length_top_mm,
        retract_length_step_mm=length_step_mm,
        retract_speed_bottom_mm_s=speed_bottom_mm_s,
        retract_speed_top_mm_s=speed_top_mm_s,
        retract_speed_step_mm_s=speed_step_mm_s,
    )
    plan = tower.make_plan(settings, retraction.bed)
    assert [segment.retract_length_mm for segment in plan.segments] == pytest.approx(
        [0.0, 0.03, 0.06, 0.09, 0.12, 0.15, 0.18, 0.2],
    )
    assert [segment.retract_speed_mm_s for segment in plan.segments] == pytest.approx(
        [20.0, 29.0, 38.0, 47.0, 56.0, 65.0, 74.0, 80.0],
    )


@pytest.mark.gcode
def test_keeps_a_real_zero_and_supports_increasing_and_constant_endpoints(
    retraction: TowerCase[tower.Settings],
) -> None:
    minimum_mm, maximum_mm = 0, 1
    slow_mm_s, fast_mm_s = 20, 40
    settings = replace(
        retraction.settings,
        relative_extrusion=True,
        retract_length_step_mm=0.5,
        retract_speed_step_mm_s=10.0,
        retract_length_bottom_mm=maximum_mm,
        retract_length_top_mm=minimum_mm,
        retract_speed_bottom_mm_s=slow_mm_s,
        retract_speed_top_mm_s=fast_mm_s,
    )
    plan = tower.make_plan(settings, retraction.bed)
    assert [(row.retract_length_mm, row.retract_speed_mm_s) for row in plan.segments] == [
        (maximum_mm, slow_mm_s),
        (0.5, 30),
        (minimum_mm, fast_mm_s),
    ]
    gcode = retraction.render(settings)
    assert f"G1 E-{maximum_mm:.5f} F1200.000" in gcode
    assert "G1 E0.50000 F1800.000" in gcode
    assert not re.search(r"^G1 E", gcode.split("; Z_HEIGHT: 6.250")[1], re.MULTILINE)
    increasing = tower.make_plan(
        replace(
            settings,
            retract_length_bottom_mm=minimum_mm,
            retract_length_top_mm=maximum_mm,
            retract_speed_top_mm_s=slow_mm_s,
        ),
        retraction.bed,
    )
    assert [(row.retract_length_mm, row.retract_speed_mm_s) for row in increasing.segments] == [
        (minimum_mm, slow_mm_s),
        (0.5, slow_mm_s),
        (maximum_mm, slow_mm_s),
    ]


@pytest.mark.gcode
def test_wide_wall_transition_is_a_travel(
    retraction: TowerCase[tower.Settings],
) -> None:
    settings = replace(retraction.settings, outer_wall_line_width_mm=1.5)
    moves = retraction.render(settings).split("; FEATURE: Outer wall\n", 1)[1].splitlines()
    assert re.search(r"^G1 X[\d.]+ Y[\d.]+ F[\d.]+$", moves[0])
    assert re.search(r"^G1 .* E[\d.]+ F[\d.]+$", moves[1])


@pytest.mark.gcode
@pytest.mark.parametrize(
    ("firmware", "command"),
    [
        ("klipper", "SET_PRESSURE_ADVANCE ADVANCE="),
        ("marlin", "M900 K"),
        ("rrf", "M572 D0 S"),
    ],
)
def test_constant_pressure_advance_emitted_once(
    retraction: TowerCase[tower.Settings],
    firmware: str,
    command: str,
) -> None:
    pressure_advance = 0.05
    settings = replace(
        retraction.settings,
        start_gcode="G28\n$LA",
        pressure_advance=pressure_advance,
        firmware=firmware,
    )
    assert retraction.render(settings).splitlines().count(f"{command}{pressure_advance}") == 1


@pytest.mark.gcode
def test_optional_pressure_advance(
    retraction: TowerCase[tower.Settings],
) -> None:
    settings = replace(retraction.settings, start_gcode="G28\n$LA", pressure_advance=None)
    assert "SET_PRESSURE_ADVANCE" not in retraction.render(settings)


@pytest.mark.orca
def test_profile_overrides(host: Mock) -> None:
    chosen_tool, mapped_tool = 0, 1
    speeds = [20, 30]
    length_key = "filament_retraction_length"
    speed_key = "retraction_speed"
    width_key = "line_width"
    pa_key = "pressure_advance"
    length_mm = 0
    line_width_mm = 0.62
    pressure_advance = 0.07
    settings_map = {
        "nozzle_diameter": [0.4, 0.6],
        "filament_map": [mapped_tool + 1],
        "retraction_length": [1.1, 1.4],
        speed_key: speeds.copy(),
        length_key: str(length_mm),
        "filament_retraction_speed": "nil",
        "outer_wall_line_width": "110%",
        "initial_layer_line_width": 0,
        width_key: line_width_mm,
        "enable_pressure_advance": [True],
        pa_key: [pressure_advance],
    }
    bundle = host.preset_bundle.return_value
    bundle.current_filament_preset_names.return_value = ["PETG"]
    bundle.full_config_value.side_effect = settings_map.get
    snapshot = integration.read_retraction_snapshot(bundle)
    assert snapshot.values["retract_length_bottom_mm"] == (length_mm, length_key)
    assert snapshot.values["first_layer_line_width_mm"] == (line_width_mm, width_key)
    assert snapshot.values["outer_wall_line_width_mm"][0] == pytest.approx(0.66, abs=5e-8)
    assert snapshot.values[pa_key] == (pressure_advance, pa_key)

    assert snapshot.tool_index == mapped_tool
    assert snapshot.values["retract_speed_top_mm_s"] == (speeds[mapped_tool], speed_key)
    chosen = integration.read_retraction_snapshot(bundle, tool_index=chosen_tool)
    assert chosen.tool_index == chosen_tool
    assert chosen.values["retract_speed_top_mm_s"] == (speeds[chosen_tool], speed_key)


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        invalid_setting("z_offset_mm", -0.25),
        invalid_setting("layer_height_mm", 0.31),
        invalid_setting("segment_height_mm", 0.5, layer_height_mm=0.3),
        invalid_setting("tower_spacing_mm", 210),
        invalid_setting("tower_width_mm", 0.5),
        invalid_setting("raft_width_mm", 15.0),
        invalid_setting(
            "raft_width_mm",
            6.0,
            tower_width_mm=5.0,
            first_layer_line_width_mm=2.0,
            outer_wall_line_width_mm=0.2,
            layer_height_mm=0.1,
        ),
        invalid_setting("tower_spacing_mm", 25.0, raft_width_mm=30.0),
        invalid_setting("retract_length_step_mm", 0.001),
        invalid_setting(
            "retract_speed_step_mm_s",
            0.1,
            retract_speed_bottom_mm_s=20.0,
            retract_speed_top_mm_s=40.0,
        ),
        ({"printable_height_mm": 26}, "retract_length_step_mm"),
    ],
)
def test_tower_limits(
    retraction: TowerCase[tower.Settings],
    changes: dict[str, Any],
    field: str,
) -> None:
    with pytest.raises(CalibrationError) as rejected:
        tower.make_plan(replace(retraction.settings, **changes), retraction.bed)
    assert rejected.value.field == field


@pytest.mark.gcode
def test_rejects_rounded_zero_z(
    retraction: TowerCase[tower.Settings],
) -> None:
    with pytest.raises(CalibrationError, match=r"error\.motion_zero_z"):
        retraction.render(replace(retraction.settings, z_offset_mm=-0.2499))


@pytest.mark.parametrize("language", ["en", "ru"])
def test_field_translations(language: str) -> None:
    for field in parameters.FIELDS:
        assert "field." + field.key in CATALOGS[language]
        assert "help." + field.key in CATALOGS[language]


@pytest.mark.parametrize("language", ["en", "ru"])
def test_step_error_translations(language: str) -> None:
    for key in ("error.step_limit", "error.no_sweep", "error.step_mismatch"):
        assert key in CATALOGS[language]


def test_separate_length_and_speed_warning_translation() -> None:
    assert (
        CATALOGS["ru"]["warning.separate_length_speed"]
        == "Рекомендуется калибровать длину и скорость откатов отдельно друг от друга"
    )


def test_rejects_an_oversized_tower_before_building_rafts(
    retraction: TowerCase[tower.Settings],
) -> None:
    settings = replace(
        retraction.settings,
        layer_height_mm=0.05,
        segment_height_mm=20,
        retract_length_bottom_mm=9.9,
        retract_length_top_mm=0.0,
        retract_length_step_mm=0.1,
        printable_height_mm=0,
    )
    with patch.object(tower, "diagonal_zigzag") as zigzag:
        with pytest.raises(CalibrationError, match=r"error\.tower_budget") as error:
            tower.make_plan(settings, retraction.bed)
        zigzag.assert_not_called()
    assert error.value.values["layers"] == 40_000
