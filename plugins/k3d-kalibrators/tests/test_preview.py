"""Verify the PA preview and the one-shot export against the same editor slice."""

import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch

import orca
import pytest
from k3d_kalibrators.common.calibrator import CalibrationOutput, ResultTable
from k3d_kalibrators.common.forms import CalibrationInputs
from k3d_kalibrators.common.placeholder import write_placeholder
from k3d_kalibrators.max_flowrate.pipeline import MaxFlowratePipeline
from k3d_kalibrators.pressure_advance.domain.calibration import Settings, make_plan
from k3d_kalibrators.pressure_advance.gcode.renderer import render_body
from k3d_kalibrators.pressure_advance.ui import controller as pa_controller
from k3d_kalibrators.ui.router import CalibratorsPage

ORIGINAL = (
    b"; EXECUTABLE_BLOCK_START\r\nPRINT_START BED=60\r\n;LAYER_CHANGE\r\n"
    b"G1 X123\r\n;TYPE:Custom\r\nPRINT_END\r\n; EXECUTABLE_BLOCK_END\r\n"
)


def preference(**payload: Any) -> dict[str, Any]:
    """A fresh controller must recover the saved choice without an active printer."""
    reply = Mock()
    pa_controller.PressureAdvanceController(reply).on_message(
        {"type": "preview_preference", **payload},
    )
    return reply.call_args.args[0]


class Preview:
    def __init__(
        self,
        storage: Path,
        host: Mock,
        launch: Mock,
        pa: CalibrationInputs[Settings],
    ) -> None:
        self.launch = launch
        self.host = host
        name = pa_controller.pa_model_name(pa.settings)
        path = write_placeholder(storage, name, (50, 50, 150, 150))
        obj = SimpleNamespace(name=name, input_file=str(path), instance_count=lambda: 1)
        host.app_info.return_value = {"mode": "editor", "version": "2.5.3"}
        host.model.return_value.id.return_value = 7
        host.model.return_value.objects.return_value = [obj]
        host.preset_bundle.return_value.full_config_value.return_value = ["K3D Kalibrators"]
        self.body = storage / pa_controller.BODY_NAME
        self.tower_body = render_body(pa.settings, make_plan(pa.settings, pa.bed), tool_index=0)
        self.body.write_text(self.tower_body, encoding="utf-8")
        self.source = storage.parent / "Metadata" / f".{os.getpid()}.0.gcode"
        self.source.parent.mkdir()
        self.source.write_bytes(ORIGINAL)
        self.finished = SimpleNamespace(id="7", code="ok", msg=str(self.source))
        self.complete = SimpleNamespace(id="7", code="ok", msg="")
        page = CalibratorsPage()
        self.route = Mock()
        page.active_route = self.route
        page.routes["pressure-advance"] = self.route
        self.page = page

    def slice(self) -> None:
        self.page.on_lifecycle_event(orca.LifecycleEvent.GCodeExportFinished, self.finished)
        self.page.on_lifecycle_event(orca.LifecycleEvent.SlicingJobComplete, self.complete)

    def export(self) -> bytes:
        exported = self.source.with_suffix(".gcode.pp")
        exported.write_bytes(ORIGINAL)
        MaxFlowratePipeline().execute(Mock(step="psGCodePostProcess", gcode_path=str(exported)))
        assert not self.body.exists()
        return exported.read_bytes()


@pytest.fixture
def job(
    storage: Path,
    host: Mock,
    monkeypatch: pytest.MonkeyPatch,
    pa: CalibrationInputs[Settings],
    request: pytest.FixtureRequest,
) -> Preview:
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(sys, "executable", str(storage.parent / "OrcaSlicer"))
    launch = Mock()
    monkeypatch.setattr("subprocess.Popen", launch)
    job = Preview(storage, host, launch, pa)
    if getattr(request, "param", True):
        preference(enabled=True)
    return job


@pytest.mark.parametrize("job", [False], indirect=True, ids=["disabled"])
def test_default_skips_slice_access_and_still_exports_calibrated_layers(job: Preview) -> None:
    assert not preference()["enabled"]
    assert not preference(enabled="true")["enabled"]
    with patch.object(Path, "open", side_effect=AssertionError("unexpected file access")):
        job.slice()
    job.launch.assert_not_called()
    job.host.ui.push_notification.assert_not_called()
    assert not (job.body.parent / "pa-preview").exists()
    assert job.body.read_text(encoding="utf-8") == job.tower_body
    result = job.export()
    assert result.count(b";LAYER_CHANGE") == 165
    assert result.count(b"SET_PRESSURE_ADVANCE ADVANCE=") == 11
    assert b"PRINT_START BED=60\r\n" in result
    assert b"PRINT_END\r\n" in result


def test_preview_preference_survives_reload_and_can_be_disabled_before_completion(
    job: Preview,
) -> None:
    assert preference()["enabled"]
    with patch.object(Path, "unlink", side_effect=PermissionError):
        failed = preference(enabled=False)
    assert failed["failed"]
    assert failed["enabled"]
    job.page.on_lifecycle_event(orca.LifecycleEvent.GCodeExportFinished, job.finished)
    assert not preference(enabled=False)["enabled"]
    assert not preference()["enabled"]
    job.host.preset_bundle.assert_not_called()
    job.page.on_lifecycle_event(orca.LifecycleEvent.SlicingJobComplete, job.complete)
    job.launch.assert_not_called()
    assert job.body.exists()


def test_slice_preview_keeps_the_editor_slice_and_one_shot_export(
    job: Preview,
    orca_data_dir: Path,
) -> None:
    with ThreadPoolExecutor(1) as worker:
        worker.submit(
            job.page.on_lifecycle_event,
            orca.LifecycleEvent.GCodeExportFinished,
            job.finished,
        ).result()
    job.host.model.assert_not_called()
    job.route.controller.on_lifecycle_event.assert_not_called()
    job.launch.assert_not_called()
    job.page.on_lifecycle_event(orca.LifecycleEvent.SlicingJobComplete, job.complete)
    job.page.on_lifecycle_event(orca.LifecycleEvent.SlicingJobComplete, job.complete)
    job.launch.assert_called_once()
    executable, flag, data, path = job.launch.call_args.args[0]
    assert (executable, flag) == (sys.executable, "--datadir")
    assert Path(data) == orca_data_dir
    preview_dir = job.body.parent / "pa-preview"
    assert Path(path).parent == preview_dir
    assert list(preview_dir.iterdir()) == [Path(path)]
    preview = Path(path).read_bytes()
    assert preview.count(b";LAYER_CHANGE") == 165
    assert preview.count(b"SET_PRESSURE_ADVANCE ADVANCE=") == 11
    assert b";TYPE:Outer wall" in preview
    assert b"PRINT_START BED=60\r\n" in preview
    assert b"PRINT_END\r\n" in preview
    assert b"G1 X123\r\n" not in preview
    assert job.source.read_bytes() == ORIGINAL
    assert job.body.read_text(encoding="utf-8") == job.tower_body

    assert job.export() == preview


def test_single_instance_warns_and_keeps_the_prepared_job(
    job: Preview,
    orca_data_dir: Path,
) -> None:
    config = orca_data_dir / "OrcaSlicer.conf"
    config.write_text('{"single_instance": true}', encoding="utf-8")
    job.slice()
    job.launch.assert_not_called()
    job.host.ui.push_notification.assert_called_once_with(
        job.host.ui.NotificationLevel.WarningNotificationLevel,
        pa_controller.CATALOGS["en"]["preview.single_instance"],
    )
    assert job.source.read_bytes() == ORIGINAL
    assert job.body.exists()


def test_reslice_leaves_the_open_viewer_intact_until_it_exits(job: Preview) -> None:
    job.slice()
    preview = Path(job.launch.call_args.args[0][-1])
    job.source.write_bytes(ORIGINAL.replace(b"BED=60", b"BED=70"))
    job.launch.return_value.poll.return_value = None
    job.slice()
    job.host.ui.push_notification.assert_called_once()
    job.launch.assert_called_once()
    assert b"BED=60" in preview.read_bytes()
    job.launch.return_value.poll.return_value = 0
    job.slice()
    assert job.launch.call_count == 2
    assert b"BED=70" in preview.read_bytes()
    assert job.body.exists()


@pytest.mark.parametrize(
    "result",
    [SimpleNamespace(code="warn"), SimpleNamespace(code="ok", id="8")],
    ids=["cancelled", "stale"],
)
def test_discard_unmatched_completion(job: Preview, result: SimpleNamespace) -> None:
    job.page.on_lifecycle_event(orca.LifecycleEvent.GCodeExportFinished, job.finished)
    job.page.on_lifecycle_event(orca.LifecycleEvent.SlicingJobComplete, result)
    job.page.on_lifecycle_event(orca.LifecycleEvent.SlicingJobComplete, job.complete)
    job.host.model.assert_not_called()
    job.launch.assert_not_called()
    assert job.body.exists()


def test_preview_discards_unrelated_slices(job: Preview) -> None:
    job.page.on_lifecycle_event(orca.LifecycleEvent.GCodeExportFinished, job.finished)
    job.page.on_lifecycle_event(orca.LifecycleEvent.SliceStarted, job.finished)
    job.page.on_lifecycle_event(orca.LifecycleEvent.SlicingJobComplete, job.complete)
    job.finished.msg = str(job.source) + ".pp"
    job.slice()
    job.host.model.assert_not_called()
    job.finished.msg = str(job.source)
    obj = job.host.model.return_value.objects()[0]
    job.host.model.return_value.objects = lambda: [
        obj,
        obj,
    ]
    job.slice()
    job.host.model.return_value.objects = lambda: [obj]
    obj.input_file = "/other/project.3mf"
    job.slice()
    job.launch.assert_not_called()
    assert job.body.exists()


def test_no_automatic_placement_shows_the_3mf_path_and_keeps_preparation(
    job: Preview,
    pa: CalibrationInputs[Settings],
) -> None:
    reply = Mock()
    controller = pa_controller.PressureAdvanceController(reply)
    controller.footprint = (50, 50, 150, 150)
    controller.placeholder_height_mm = 33.0
    controller.model_name = pa_controller.pa_model_name(pa.settings)
    job.host.model.return_value.objects = list
    with (
        patch.object(sys, "platform", "win32"),
        patch.object(pa_controller, "open_in_current_orca", side_effect=RuntimeError),
    ):
        controller.publish_job(
            CalibrationOutput(job.tower_body, "pa", ResultTable((), ())),
            controller.catalogs["en"],
        )
    message = reply.call_args.args[0]
    assert str(job.body.parent / controller.model_name) in message["message"]
    assert job.body.read_text(encoding="utf-8") == job.tower_body


@pytest.mark.parametrize("source", [ORIGINAL, b"G28\n"], ids=["denied", "missing-markers"])
def test_preview_failures_keep_the_slice_and_pending_job(job: Preview, source: bytes) -> None:
    job.source.write_bytes(source)
    job.launch.side_effect = PermissionError("denied")
    job.slice()
    assert job.launch.call_count == int(source == ORIGINAL)
    job.host.ui.push_notification.assert_called_once()
    assert job.source.read_bytes() == source
    assert job.body.read_text(encoding="utf-8") == job.tower_body
