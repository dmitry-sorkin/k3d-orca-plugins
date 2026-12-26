"""Test native boundaries without opening a dialog or starting Orca."""

import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from k3d_kalibrators.common import preview
from k3d_kalibrators.common.errors import CalibrationError
from k3d_kalibrators.common.jobs import require_tower_budget, save_job
from k3d_kalibrators.common.preferences import TranslationPreferences
from k3d_kalibrators.max_flowrate.ui import save_dialog


@pytest.mark.parametrize(
    "encoding",
    [
        "utf-8-sig",
        "utf-16",
        "cp1251",
    ],
)
def test_open_spreadsheet_uses_export_encoding(tmp_path: Path, encoding: str) -> None:
    csv = tmp_path / "data.csv"
    contents = "№,длина"
    csv.write_bytes(contents.encode(encoding))
    with patch.object(save_dialog, "_file_path", return_value=csv):
        result = save_dialog.open_text_file()
        assert result == save_dialog.TextFile(str(csv), contents)


def test_dialog_cancellation() -> None:
    with patch.object(save_dialog, "_file_path", return_value=None):
        assert save_dialog.open_text_file() is None
        assert save_dialog.save_text_file("values.csv", "x") is None
        assert save_dialog.save_png_file("chart.png", b"\x89PNG\r\n\x1a\n") is None


def test_invalid_png_is_rejected_before_save() -> None:
    with patch.object(save_dialog, "_file_path") as dialog, pytest.raises(ValueError, match="PNG"):
        save_dialog.save_png_file("chart.png", b"invalid")
    dialog.assert_not_called()


def test_csv_preserves_line_endings(tmp_path: Path) -> None:
    csv = tmp_path / "values.csv"
    contents = "a,b\r\n"
    with patch.object(save_dialog, "_file_path", return_value=csv):
        assert save_dialog.save_text_file(csv.name, contents) == str(csv)
    assert csv.read_bytes() == contents.encode()


@pytest.fixture
def orca_executable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
) -> Path:
    system = getattr(request, "param", "linux")
    names = {"darwin": "OrcaSlicer", "win32": "orca-slicer.exe", "linux": "Orca Slicer.AppImage"}
    executable = tmp_path.resolve() / names[system]
    executable.touch()
    monkeypatch.setattr(sys, "platform", system)
    if system == "linux":
        monkeypatch.setenv("APPIMAGE", str(executable))
    else:
        monkeypatch.setattr(sys, "executable", str(executable))
    return executable


@pytest.mark.parametrize("orca_executable", ["darwin", "win32", "linux"], indirect=True)
def test_separate_preview_keeps_path_arguments_intact(
    tmp_path: Path,
    orca_executable: Path,
) -> None:
    data = tmp_path / "K3D preview"
    path = data / "test.gcode"
    with patch.object(subprocess, "Popen") as launch:
        assert preview.open_in_separate_preview(path, data) is launch.return_value
        launch.assert_called_once_with([str(orca_executable), "--datadir", str(data), str(path)])


def test_linux_opens_the_calibration_in_a_detached_session(orca_executable: Path) -> None:
    destination = orca_executable.parent / "job.3mf"
    with patch.object(subprocess, "Popen") as launch:
        preview.open_in_current_orca(destination)
    launch.assert_called_once_with(
        [str(orca_executable), str(destination)],
        close_fds=True,
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def test_linux_reports_launch_failure_and_missing_executable(orca_executable: Path) -> None:
    job = orca_executable.parent / "test.gcode"
    with (
        patch.object(subprocess, "Popen", side_effect=OSError),
        pytest.raises(RuntimeError, match="Could not start"),
    ):
        preview.open_in_current_orca(job)
    orca_executable.unlink()
    with pytest.raises(RuntimeError, match="could not be identified"):
        preview.open_in_separate_preview(job, orca_executable.parent)


def test_tower_budget_allows_exactly_100000_wall_lines() -> None:
    require_tower_budget(1001, 100)
    with pytest.raises(CalibrationError, match="tower_budget"):
        require_tower_budget(1002, 100)


def test_identical_jobs_keep_separate_files(tmp_path: Path) -> None:
    count = 2
    body = "G1 X1\n"
    jobs = {save_job(tmp_path, body, "tower") for _ in range(count)}
    assert len(jobs) == count
    assert set((tmp_path / "jobs").iterdir()) == jobs
    assert all(path.read_bytes() == body.encode() for path in jobs)


def test_macos_rejects_direct_import_and_unknown_preview_executable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    with pytest.raises(RuntimeError, match="Windows and Linux"):
        preview.open_in_current_preview(tmp_path / "job.gcode")
    monkeypatch.setattr(sys, "executable", str(tmp_path / "unrelated"))
    with pytest.raises(RuntimeError, match="could not be identified"):
        preview.open_in_separate_preview(tmp_path / "job.gcode", tmp_path)


def test_profile_refresh_does_not_rewrite_language_preferences(
    tmp_path: Path,
) -> None:
    storage = TranslationPreferences(tmp_path)
    saved = storage.read()
    storage.apply_action(saved, "refresh", {}, {})
    storage.apply_action(saved, "language", {"language": "missing"}, {})
    assert not (tmp_path / "language.json").exists()
    language = "ru"
    storage.apply_action(saved, "language", {"language": language}, {})
    assert TranslationPreferences(tmp_path).read() == {"language": language, "custom": {}}
