"""Expose the assembled wheel before test collection and isolate mutable Orca state."""

from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock
from weakref import WeakSet

import pytest
from plugin_fixture import RecordingPage, identity, installed_plugin


def pytest_sessionstart(session: pytest.Session) -> None:
    """Allow ordinary, type-checked imports from one unpacked wheel per pytest run."""
    stack = ExitStack()
    session.config.add_cleanup(stack.close)
    orca = stack.enter_context(installed_plugin())
    orca.pages.PagesPluginCapabilityBase = RecordingPage
    orca.plugin = Mock(side_effect=identity)
    orca.LifecycleEvent = SimpleNamespace(
        ObjectAdded="added",
        ObjectTransformed="transform",
        PresetSelected="preset_selected",
        SliceStarted="slice",
        GCodeExportStarted="export_start",
        GCodeExportFinished="export_finish",
        SlicingJobComplete="complete",
        ProjectClosed="close",
        NewProject="new",
    )
    orca.LifecycleEvtCode = SimpleNamespace(Ok="ok")


@pytest.fixture
def orca_data_dir(tmp_path: Path) -> Path:
    return tmp_path / "OrcaSlicer"


@pytest.fixture
def storage(orca_data_dir: Path) -> Path:
    """Mirror Orca's storage layout and isolate searches for sibling plugin versions."""
    directory = orca_data_dir / "orca_plugins" / "plugin_data" / "k3d_kalibrators"
    directory.mkdir(parents=True)
    return directory


@pytest.fixture
def host(storage: Path, monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Give each integration case its own printer, draft sessions and notification state."""
    import orca
    from k3d_kalibrators.accuracy.ui import page
    from k3d_kalibrators.accuracy.ui.notifications import AccuracyNotifications
    from k3d_kalibrators.common import preferences
    from k3d_kalibrators.common.session import CalibrationSession
    from k3d_kalibrators.max_flowrate.ui import controller as flow
    from k3d_kalibrators.max_flowrate.ui.session import MaxFlowrateSession
    from k3d_kalibrators.pressure_advance.ui import controller as pa
    from k3d_kalibrators.pressure_advance.ui import preview
    from k3d_kalibrators.retraction.ui import controller as retract
    from k3d_kalibrators.ui import router

    monkeypatch.setattr(flow, "SESSION", MaxFlowrateSession())
    monkeypatch.setattr(pa, "SESSION", CalibrationSession(pa.FIELDS))
    monkeypatch.setattr(preview, "SESSION", pa.SESSION)
    monkeypatch.setattr(retract, "SESSION", CalibrationSession(retract.FIELDS))
    monkeypatch.setattr(preferences, "_LANGUAGE_LISTENERS", WeakSet())
    notifications = AccuracyNotifications()
    monkeypatch.setattr(page, "ACCURACY_NOTIFICATIONS", notifications)
    monkeypatch.setattr(router, "ACCURACY_NOTIFICATIONS", notifications)

    host = Mock()
    host.plugin.storage.return_value = str(storage)
    host.model.return_value.id.return_value = 1
    host.model.return_value.objects.return_value = list[SimpleNamespace]()
    host.plater.return_value.project_path.return_value = ""
    host.app_info.return_value = dict[str, str]()
    host.app_language.return_value = ""
    bundle = host.preset_bundle.return_value
    bundle.current_printer_preset.return_value.name = "Test Printer"
    bundle.current_process_preset.return_value.name = "Test Process"
    bundle.current_filament_preset_names.return_value = ["Test Filament"]
    monkeypatch.setattr(orca, "host", host, raising=False)
    monkeypatch.setattr(orca, "ExecutionResult", Mock())
    return host


@pytest.fixture(params=[True, False], ids=["relative", "absolute"])
def relative(request: pytest.FixtureRequest) -> bool:
    return request.param


@pytest.fixture
def profile(host: Mock) -> dict[str, Any]:
    values: dict[str, Any] = {
        "nozzle_diameter": [0.4],
        "nozzle_temperature_initial_layer": [210],
        "printable_area": [
            [0, 0],
            [220, 0],
            [220, 220],
            [0, 220],
        ],
        "printable_height": 250,
        "gcode_flavor": "klipper",
        "hot_plate_temp_initial_layer": [60],
        "machine_start_gcode": "G28",
        "machine_end_gcode": "M104 S0",
        "default_acceleration": 5000,
        "outer_wall_acceleration": "60%",
        "filament_flow_ratio": [0.98],
        "fan_max_speed": [75],
        "slicing_pipeline_plugin": ["K3D Kalibrators"],
    }
    host.preset_bundle.return_value.full_config_value.side_effect = values.get
    return values
