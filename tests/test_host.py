"""Test native boundaries without opening a dialog or starting Orca."""

import sys
from pathlib import Path
from unittest.mock import patch

import pytest


@pytest.mark.parametrize(
    "encoding",
    [
        "utf-8-sig",
        "utf-16",
        "cp1251",
    ],
)
def test_open_spreadsheet_uses_export_encoding(plugin: None, tmp_path: Path, encoding: str) -> None:
    from k3d_kalibrators.max_flowrate.ui import save_dialog

    csv = tmp_path / "data.csv"
    contents = "№,длина"
    csv.write_bytes(contents.encode(encoding))
    with patch.object(save_dialog, "_file_path", return_value=csv):
        result = save_dialog.open_text_file()
        assert result == save_dialog.TextFile(str(csv), contents)


def test_dialog_cancellation_and_file_formats(plugin: None, tmp_path: Path) -> None:
    from k3d_kalibrators.max_flowrate.ui import save_dialog

    with patch.object(save_dialog, "_file_path", return_value=None):
        assert save_dialog.open_text_file() is None
        assert save_dialog.save_text_file("values.csv", "x") is None
        assert save_dialog.save_png_file("chart.png", b"\x89PNG\r\n\x1a\n") is None
    with pytest.raises(ValueError, match="PNG"):
        save_dialog.save_png_file("chart.png", b"invalid")
    csv = tmp_path / "values.csv"
    with patch.object(save_dialog, "_file_path", return_value=csv):
        assert save_dialog.save_text_file("values.csv", "a,b\r\n") == str(csv)
    assert csv.read_bytes() == b"a,b\r\n"


def test_preview_uses_its_own_profile(
    plugin: None,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from k3d_kalibrators.common import preview

    executable = tmp_path / "Orca Slicer.AppImage"
    executable.touch()
    data = tmp_path / "preview data"
    job = tmp_path / "test.gcode"
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("APPIMAGE", str(executable))
    with patch.object(preview.subprocess, "Popen") as launch:
        preview.open_in_separate_preview(job, data)
        launch.assert_called_once_with(
            [
                str(executable.resolve()),
                "--datadir",
                str(data),
                str(job),
            ],
        )
        launch.side_effect = OSError
        with pytest.raises(RuntimeError, match="Could not start"):
            preview.open_in_current_orca(job)
    monkeypatch.setenv("APPIMAGE", str(data))
    with pytest.raises(RuntimeError, match="could not be identified"):
        preview.open_in_separate_preview(job, data)


def test_unique_jobs_and_wall_limit(plugin: None, tmp_path: Path) -> None:
    from k3d_kalibrators.common.errors import CalibrationError
    from k3d_kalibrators.common.jobs import require_tower_budget, save_job

    require_tower_budget(1001, 100)
    with pytest.raises(CalibrationError, match="tower_budget"):
        require_tower_budget(1002, 100)
    jobs = {save_job(tmp_path, "G1 X1\n", "tower") for _ in range(2)}
    assert len(jobs) == 2
    assert set((tmp_path / "jobs").iterdir()) == jobs
    assert all(path.read_bytes() == b"G1 X1\n" for path in jobs)


def test_profile_poll_handles_unavailable_host(plugin: None) -> None:
    from unittest.mock import Mock

    from k3d_kalibrators.max_flowrate.ui.controller import MaxFlowrateController

    send = Mock()
    controller = MaxFlowrateController(send)
    with (
        patch.object(controller, "plate_is_empty", side_effect=RuntimeError),
        patch.object(controller, "pipeline_ready", side_effect=RuntimeError),
        patch.object(controller, "preparation_ready", return_value=False),
    ):
        controller.on_message({"type": "preparation_state", "poll": True})
    send.assert_called_once_with(
        {
            "type": "preparation_state",
            "prepared": False,
            "plate": False,
            "plate_own_only": False,
            "pipeline": False,
            "poll": True,
        },
    )
    controller.disconnect()


def test_platform_preview_commands(
    plugin: None,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from k3d_kalibrators.common import preview

    monkeypatch.setattr(sys, "platform", "darwin")
    with pytest.raises(RuntimeError, match="Windows and Linux"):
        preview.open_in_current_preview(tmp_path / "job.gcode")
    monkeypatch.setattr(sys, "executable", str(tmp_path / "unrelated"))
    with pytest.raises(RuntimeError, match="could not be identified"):
        preview.open_in_separate_preview(tmp_path / "job.gcode", tmp_path)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "OrcaSlicer"))
    with patch.object(preview.subprocess, "Popen") as launch:
        preview.open_in_separate_preview(tmp_path / "job.gcode", tmp_path)
        launch.assert_called_once_with(
            [
                sys.executable,
                "--datadir",
                str(tmp_path),
                str(tmp_path / "job.gcode"),
            ],
        )


def test_profile_refresh_does_not_rewrite_language_preferences(
    plugin: None,
    tmp_path: Path,
) -> None:
    from k3d_kalibrators.common.preferences import TranslationPreferences

    storage = TranslationPreferences(tmp_path)
    saved = storage.defaults()
    with patch.object(storage, "save") as save:
        assert not storage.apply_action(saved, "refresh", {}, {})
        assert not storage.apply_action(saved, "language", {"language": "missing"}, {})
        save.assert_not_called()
        storage.apply_action(saved, "language", {"language": "ru"}, {})
        save.assert_called_once_with({"language": "ru", "custom": {}})


def test_profile_switch_rejects_a_missing_tool_before_falling_back(plugin: None) -> None:
    from types import SimpleNamespace
    from unittest.mock import Mock

    import orca
    from k3d_kalibrators.common.errors import CalibrationError
    from k3d_kalibrators.common.profiles import read_snapshot
    from k3d_kalibrators.max_flowrate.ui.controller import MaxFlowrateController
    from k3d_kalibrators.max_flowrate.ui.session import MaxFlowrateSession

    bundle = Mock()
    bundle.current_printer_preset.return_value.name = "Printer"
    bundle.current_process_preset.return_value.name = "Process"
    bundle.current_filament_preset_names.return_value = ["PLA"]
    bundle.full_config_value.side_effect = {"nozzle_diameter": [0.4], "filament_map": [1]}.get
    with pytest.raises(CalibrationError, match=r"error\.tool"):
        read_snapshot(bundle, tool_index=1)
    session = MaxFlowrateSession()
    controller = MaxFlowrateController(Mock(), session)
    session.tool_index = 1
    with patch.object(
        orca,
        "host",
        SimpleNamespace(preset_bundle=Mock(return_value=bundle)),
        create=True,
    ):
        with pytest.raises(CalibrationError, match=r"error\.tool"):
            controller._action_snapshot("generate", {})
        assert controller.session.tool_index is None
        assert controller.current_snapshot().tool_index == 0
    controller.disconnect()
