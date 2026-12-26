"""Resolve the two tower profiles through their real form schemas."""

from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from k3d_kalibrators.common.forms import Field, Values
    from k3d_kalibrators.pressure_advance.domain.calibration import Settings as PASettings
    from k3d_kalibrators.retraction.domain.calibration import Settings as RetractionSettings

    from tests.tower_case import TowerCase


def tower_values(fields: "tuple[Field, ...]", size: int) -> "Values":
    from k3d_kalibrators.common.forms import resolve_fields

    resolved = resolve_fields(
        fields,
        {},
        {
            "firmware": "klipper",
            "bed_polygon": ((0, 0), (size, 0), (size, size), (0, size)),
            "printable_height_mm": 250,
            "nozzle_diameter_mm": 0.4,
            "nozzle_temperature_c": 210,
            "bed_temperature_c": 60,
            "start_gcode": "G28\nM109 S$HOTTEMP",
            "end_gcode": "M104 S0",
        },
    )
    assert not resolved.errors
    return resolved.values


@pytest.fixture
def pa_values() -> "Values":
    from k3d_kalibrators.pressure_advance.parameters import FIELDS

    return tower_values(FIELDS, 220)


@pytest.fixture
def pa(pa_values: "Values") -> "TowerCase[PASettings]":
    from k3d_kalibrators.pressure_advance.parameters import settings_and_bed

    from tests.tower_case import TowerCase

    inputs = settings_and_bed(pa_values)
    return TowerCase(inputs.settings, inputs.bed)


@pytest.fixture
def retraction() -> "TowerCase[RetractionSettings]":
    from k3d_kalibrators.retraction.parameters import FIELDS, settings_and_bed

    from tests.tower_case import TowerCase

    inputs = settings_and_bed(tower_values(FIELDS, 235))
    return TowerCase(inputs.settings, inputs.bed)
