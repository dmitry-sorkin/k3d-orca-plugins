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

from tests.tower_case import TowerCase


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
    assert len(walls) == 119
    assert [layer.tower_paths[0][0][0][0] > 117.5 for layer in walls[:4]] == order
    first_tower = plan.right_tower if settings.hard_mode else plan.left_tower
    assert walls[11].tower_paths[0] == first_tower.separator_perimeters
    assert walls[11].z_mm == 3.25
    assert walls[-1].z_mm == 30
    assert retraction.render(settings).count("; CHANGE_LAYER") == 120


def test_keeps_a_real_zero_and_supports_increasing_and_constant_endpoints(
    retraction: TowerCase[tower.Settings],
) -> None:
    settings = replace(
        retraction.settings,
        relative_extrusion=True,
        segment_count=3,
        retract_length_bottom_mm=1,
        retract_length_top_mm=0,
        retract_speed_bottom_mm_s=20,
        retract_speed_top_mm_s=40,
    )
    plan = tower.make_plan(settings, retraction.bed)
    assert [(row.retract_length_mm, row.retract_speed_mm_s) for row in plan.segments] == [
        (1, 20),
        (0.5, 30),
        (0, 40),
    ]
    gcode = retraction.render(settings)
    assert "G1 E-1.00000 F1200.000" in gcode
    assert "G1 E0.50000 F1800.000" in gcode
    assert not re.search(r"^G1 E", gcode.split("; Z_HEIGHT: 6.250")[1], re.MULTILINE)
    increasing = tower.make_plan(
        replace(
            settings,
            retract_length_bottom_mm=0,
            retract_length_top_mm=1,
            retract_speed_top_mm_s=20,
        ),
        retraction.bed,
    )
    assert [(row.retract_length_mm, row.retract_speed_mm_s) for row in increasing.segments] == [
        (0, 20),
        (0.5, 20),
        (1, 20),
    ]


def test_wide_wall_transition_is_a_travel(
    retraction: TowerCase[tower.Settings],
) -> None:
    settings = replace(retraction.settings, outer_wall_line_width_mm=1.5)
    moves = retraction.render(settings).split("; FEATURE: Outer wall\n", 1)[1].splitlines()
    assert re.search(r"^G1 X[\d.]+ Y[\d.]+ F[\d.]+$", moves[0])
    assert re.search(r"^G1 .* E[\d.]+ F[\d.]+$", moves[1])


@pytest.mark.parametrize(
    ("firmware", "command"),
    [
        ("klipper", "SET_PRESSURE_ADVANCE ADVANCE=0.05"),
        ("marlin", "M900 K0.05"),
        ("rrf", "M572 D0 S0.05"),
    ],
)
def test_constant_pressure_advance_emitted_once(
    retraction: TowerCase[tower.Settings],
    firmware: str,
    command: str,
) -> None:
    settings = replace(
        retraction.settings,
        start_gcode="G28\n$LA",
        pressure_advance=0.05,
        firmware=firmware,
    )
    assert retraction.render(settings).splitlines().count(command) == 1


def test_optional_pressure_advance(
    retraction: TowerCase[tower.Settings],
) -> None:
    settings = replace(retraction.settings, start_gcode="G28\n$LA", pressure_advance=None)
    assert "SET_PRESSURE_ADVANCE" not in retraction.render(settings)


def test_profile_overrides(host: Mock) -> None:
    settings_map = {
        "nozzle_diameter": [0.4, 0.6],
        "filament_map": [2],
        "retraction_length": [1.1, 1.4],
        "retraction_speed": [20, 30],
        "filament_retraction_length": "0",
        "filament_retraction_speed": "nil",
        "outer_wall_line_width": "110%",
        "initial_layer_line_width": 0,
        "line_width": 0.62,
        "enable_pressure_advance": [True],
        "pressure_advance": [0.07],
    }
    bundle = host.preset_bundle.return_value
    bundle.current_filament_preset_names.return_value = ["PETG"]
    bundle.full_config_value.side_effect = settings_map.get
    snapshot = integration.read_retraction_snapshot(bundle)
    assert snapshot.values["retract_length_bottom_mm"] == (0, "filament_retraction_length")
    assert snapshot.values["first_layer_line_width_mm"] == (0.62, "line_width")
    assert snapshot.values["outer_wall_line_width_mm"][0] == pytest.approx(0.66, abs=5e-8)
    assert snapshot.values["pressure_advance"] == (0.07, "pressure_advance")

    # The tool chosen on the page decides which retraction vector is read:
    # filament_map maps the slot to T1 here, the explicit choice is T0.
    assert snapshot.tool_index == 1
    assert snapshot.values["retract_speed_top_mm_s"] == (30, "retraction_speed")
    chosen = integration.read_retraction_snapshot(bundle, tool_index=0)
    assert chosen.tool_index == 0
    assert chosen.values["retract_speed_top_mm_s"] == (20, "retraction_speed")


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"z_offset_mm": -0.25}, "z_offset_mm"),
        ({"layer_height_mm": 0.31}, "layer_height_mm"),
        ({"segment_height_mm": 0.5, "layer_height_mm": 0.3}, "segment_height_mm"),
        ({"tower_spacing_mm": 210}, "tower_spacing_mm"),
        ({"printable_height_mm": 29}, "segment_count"),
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


def test_rejects_an_oversized_tower_before_building_rafts(
    retraction: TowerCase[tower.Settings],
) -> None:
    settings = replace(
        retraction.settings,
        layer_height_mm=0.05,
        segment_height_mm=20,
        segment_count=100,
        printable_height_mm=0,
    )
    with patch.object(tower, "diagonal_zigzag") as zigzag:
        with pytest.raises(CalibrationError, match=r"error\.tower_budget") as error:
            tower.make_plan(settings, retraction.bed)
        zigzag.assert_not_called()
    assert error.value.values["layers"] == 40_000
