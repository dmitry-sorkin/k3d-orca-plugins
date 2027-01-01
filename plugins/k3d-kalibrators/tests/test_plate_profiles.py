"""Read the active plate's filament map instead of Orca's global fallback."""

from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from k3d_kalibrators.common.live_profiles import current_profiles
from k3d_kalibrators.common.plate_profiles import PlateProfileSource, read_plate_filament_map
from k3d_kalibrators.common.profiles import read_snapshot

from tests.orca_project import write_plate_maps


@pytest.mark.parametrize(
    ("plate", "expected"),
    [(0, (1, 2, 1)), (1, (2, 1, 1)), (2, None)],
    ids=["first-plate", "second-plate", "missing-plate"],
)
def test_reads_the_requested_plate_mapping(
    tmp_path: Path,
    plate: int,
    expected: tuple[int, ...] | None,
) -> None:
    project = write_plate_maps(
        tmp_path / "h2d.3mf",
        {0: "1 2 1", 1: "2 1 1"},
    )
    assert read_plate_filament_map(project, plate) == expected


@pytest.mark.parametrize("mapping", [None, "", "1 0 2", "1 x 2"])
def test_missing_or_invalid_plate_mapping_falls_back_to_global(
    tmp_path: Path,
    mapping: str | None,
) -> None:
    project = write_plate_maps(tmp_path / "h2d.3mf", {0: mapping})
    assert read_plate_filament_map(project, 0) is None


def test_plate_profile_source_replaces_only_the_filament_map(host: Mock) -> None:
    bundle = host.preset_bundle.return_value
    names = ["PPA-GF", "H2D PLA", "ABS"]
    diameters = [0.4, 0.6]
    bundle.current_filament_preset_names.return_value = names
    host_values: dict[str, Any] = {
        "nozzle_diameter": diameters,
        "extruder_printable_height": [250, 250],
        "filament_map": [1, 1, 1],
    }
    bundle.full_config_value.side_effect = host_values.get

    source = PlateProfileSource(bundle, (1, 2, 1))
    snapshot = read_snapshot(source, filament_index=1)

    assert snapshot.filament_names == tuple(names)
    assert snapshot.filament_tools == (0, 1, 0)
    assert snapshot.tool_index == 1
    assert snapshot.tool_diameters == tuple(diameters)
    assert source.full_config_value("nozzle_diameter") == diameters


def test_single_tool_profiles_skip_the_project_export(host: Mock, profile: dict[str, Any]) -> None:
    bundle = host.preset_bundle.return_value
    profile.update(nozzle_diameter=[0.4], filament_map=[1])

    assert current_profiles(refresh=True) is bundle
    host.plater.return_value.export_3mf_copy.assert_not_called()
