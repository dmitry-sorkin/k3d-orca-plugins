"""Shared G-code contracts for the two tower calibrators."""

import re
from dataclasses import replace

import pytest
from k3d_kalibrators.pressure_advance.domain import calibration as pressure
from k3d_kalibrators.retraction.domain import calibration as retract

from tests.gcode import assert_tool_selection
from tests.tower_case import TowerCase

pytestmark = pytest.mark.gcode

Tower = TowerCase[pressure.Settings] | TowerCase[retract.Settings]


@pytest.fixture(params=["pressure-advance", "retraction"])
def tower(
    request: pytest.FixtureRequest,
    pa: TowerCase[pressure.Settings],
    retraction: TowerCase[retract.Settings],
) -> Tower:
    return pa if request.param == "pressure-advance" else retraction


def test_flow_scales_only_deposition(tower: Tower, relative: bool) -> None:
    normal_percent, reduced_percent = 100, 80
    settings = replace(tower.settings, relative_extrusion=relative, flow_percent=normal_percent)
    if isinstance(settings, pressure.Settings):
        length_mm = 1
        settings = replace(
            settings,
            retract_length_mm=length_mm,
            retract_speed_mm_s=35,
            deretract_speed_mm_s=35,
        )
        feedrate, deposition = 2100, r"^G1 [XY][\d.]+ E([\d.]+) "
    else:
        length_mm = settings.retract_length_bottom_mm
        feedrate, deposition = 1800, r"^G1 X182\.500 E([\d.]+) F1800\.000$"
    normal = tower.render(settings)
    reduced = tower.render(replace(settings, flow_percent=reduced_percent))
    assert "M221 S100" in reduced
    for gcode in (normal, reduced):
        pair = re.findall(rf"^G1 E(-?[\d.]+) F{feedrate}\.000$", gcode, re.MULTILINE)[:2]
        assert list(map(float, pair)) == [-length_mm, length_mm if relative else 0]
    baseline = float(re.findall(deposition, normal, re.MULTILINE)[0])
    low = float(re.findall(deposition, reduced, re.MULTILINE)[0])
    assert low / baseline == pytest.approx(reduced_percent / normal_percent, abs=5e-6)


def test_select_tool_only_on_multi_tool_printers(
    tower: Tower,
) -> None:
    assert_tool_selection(tower.render(tower.settings), None)
    assert_tool_selection(tower.render(tower.settings, tool_count=2), 1)
