"""A two-tool profile shared by form and geometry tests."""

from typing import Any
from unittest.mock import Mock

import pytest


@pytest.fixture
def end_gcode() -> str:
    return "M104 S0\nM140 S0"


@pytest.fixture
def filament_retract_speed_mm_s() -> int:
    return 45


@pytest.fixture
def flow_config(end_gcode: str, filament_retract_speed_mm_s: int) -> dict[str, Any]:
    return {
        "nozzle_diameter": [0.4, 0.6],
        "filament_map": [1, 2],
        "gcode_flavor": "klipper",
        "curr_bed_type": "Textured PEI Plate",
        "textured_plate_temp_initial_layer": [55, 80],
        "nozzle_temperature_initial_layer": [215, 235],
        "filament_diameter": [1.75, 1.75],
        "printable_area": "0x0,235x0,235x235,0x235",
        "retraction_length": [1.2, 1.5],
        "filament_retraction_length": [
            None,
            0,
        ],
        "filament_retraction_speed": f"nil,{filament_retract_speed_mm_s}",
        "retraction_speed": [35, 40],
        "deretraction_speed": [0, 0],
        "machine_start_gcode": r"G28\nM109 S$HOTTEMP",
        "machine_end_gcode": end_gcode.replace("\n", r"\n"),
        "belt_printer": "0",
        "use_relative_e_distances": "1",
        "use_firmware_retraction": "0",
    }


@pytest.fixture
def bundle(host: Mock, flow_config: dict[str, Any]) -> Mock:
    bundle = host.preset_bundle.return_value
    bundle.current_filament_preset_names.return_value = ["PLA", "PETG"]
    bundle.full_config_value.side_effect = flow_config.get
    return bundle
