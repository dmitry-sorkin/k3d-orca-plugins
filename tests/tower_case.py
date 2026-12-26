"""Render either tower with the bed resolved by its own form schema."""

from typing import TypeVar

from k3d_kalibrators.common.forms import CalibrationInputs
from k3d_kalibrators.pressure_advance.domain import calibration as pressure
from k3d_kalibrators.pressure_advance.gcode import renderer as pa_renderer
from k3d_kalibrators.retraction.domain import calibration as retract
from k3d_kalibrators.retraction.gcode import renderer as retract_renderer

_Settings = TypeVar("_Settings", pressure.Settings, retract.Settings)


def invalid_setting(field: str, value: float, **other: float) -> tuple[dict[str, float], str]:
    """Pair a bad input with the field that should report the error."""
    return ({field: value, **other}, field)


class TowerCase(CalibrationInputs[_Settings]):
    def render(self, settings: pressure.Settings | retract.Settings, *, tool_count: int = 1) -> str:
        if isinstance(settings, pressure.Settings):
            return pa_renderer.generate_gcode(
                settings,
                pressure.make_plan(settings, self.bed),
                tool_index=tool_count - 1,
                filament_index=0,
                tool_count=tool_count,
            )
        return retract_renderer.generate_gcode(
            settings,
            retract.make_plan(settings, self.bed),
            tool_index=tool_count - 1,
            filament_index=0,
            tool_count=tool_count,
        )
