"""Shared G-code contracts for the two tower calibrators."""

import re
from dataclasses import replace

import pytest
from k3d_kalibrators.pressure_advance.domain import calibration as pressure
from k3d_kalibrators.retraction.domain import calibration as retract

from tests.tower_case import TowerCase

Tower = TowerCase[pressure.Settings] | TowerCase[retract.Settings]


@pytest.fixture(params=["pressure-advance", "retraction"])
def tower(
    request: pytest.FixtureRequest,
    pa: TowerCase[pressure.Settings],
    retraction: TowerCase[retract.Settings],
) -> Tower:
    return pa if request.param == "pressure-advance" else retraction


def test_flow_scales_only_deposition(tower: Tower, relative: bool) -> None:
    settings = replace(tower.settings, relative_extrusion=relative, flow_percent=100)
    if isinstance(settings, pressure.Settings):
        settings = replace(
            settings,
            retract_length_mm=1,
            retract_speed_mm_s=35,
            deretract_speed_mm_s=35,
        )
        feedrate, deposition = 2100, r"^G1 [XY][\d.]+ E([\d.]+) "
    else:
        feedrate, deposition = 1800, r"^G1 X182\.500 E([\d.]+) F1800\.000$"
    normal = tower.render(settings)
    reduced = tower.render(replace(settings, flow_percent=80))
    assert "M221 S100" in reduced
    for gcode in (normal, reduced):
        pair = re.findall(rf"^G1 E(-?[\d.]+) F{feedrate}\.000$", gcode, re.MULTILINE)[:2]
        assert list(map(float, pair)) == [-1, 1 if relative else 0]
    baseline = float(re.findall(deposition, normal, re.MULTILINE)[0])
    low = float(re.findall(deposition, reduced, re.MULTILINE)[0])
    assert low / baseline == pytest.approx(0.8, abs=5e-6)


def test_select_tool_only_on_multi_tool_printers(
    tower: Tower,
) -> None:
    assert "Select the calibration tool" not in tower.render(tower.settings)
    gcode = tower.render(tower.settings, tool_count=2)
    assert gcode.index("T1 ; Select the calibration tool") < gcode.index("G21 ; Use millimeters")
