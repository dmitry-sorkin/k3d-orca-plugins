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
from k3d_kalibrators.max_flowrate.pipeline import MaxFlowratePipeline
from k3d_kalibrators.pressure_advance.ui import controller as pa_controller
from k3d_kalibrators.pressure_advance.ui.page import PressureAdvancePage
from k3d_kalibrators.retraction.ui import controller as retraction_controller
from k3d_kalibrators.retraction.ui.page import RetractionPage
from k3d_kalibrators.ui.router import CalibratorsPage
from plugin_fixture import View

pytestmark = [
    pytest.mark.orca,
    pytest.mark.gcode,
    pytest.mark.usefixtures("profile"),
]

BED_TEMPERATURE_C = 60
START = f"PRINT_START BED={BED_TEMPERATURE_C}\r\n".encode()
END = b"PRINT_END\r\n"
MODEL_MOVE = b"G1 X123\r\n"
ORIGINAL = (
    b"; EXECUTABLE_BLOCK_START\r\n"
    + START
    + b";LAYER_CHANGE\r\n"
    + MODEL_MOVE
    + b";TYPE:Custom\r\n"
    + END
    + b"; EXECUTABLE_BLOCK_END\r\n"
)


def preference(**payload: Any) -> dict[str, Any]:
    """Read or update the saved preview choice from a fresh page."""
    return View(PressureAdvancePage()).send("preview_preference", **payload)


def retraction_preference(**payload: Any) -> dict[str, Any]:
    """Read or update the retraction preview choice from a fresh page."""
    return View(RetractionPage()).send("preview_preference", **payload)


class Preview(View[CalibratorsPage]):
    def __init__(self, storage: Path, host: Mock, launch: Mock) -> None:
        super().__init__(CalibratorsPage())
        self.launch = launch
        self.host = host
        route = self.send("open", key="pressure-advance")
        with (
            patch.object(sys, "platform", "win32"),
            patch.object(pa_controller, "open_in_current_orca"),
        ):
            result = self.send(
                "route_message",
                route_id=route["route_id"],
                payload={"type": "generate", "overrides": {"bed_temperature_c": BED_TEMPERATURE_C}},
            )["payload"]
        assert result["type"] == "wizard_done"
        path = Path(result["path"])
        obj = SimpleNamespace(name=path.name, input_file=str(path), instance_count=lambda: 1)
        host.reset_mock()
        host.app_info.return_value = {"mode": "editor", "version": "2.5.3"}
        model_id = 7
        host.model.return_value.id.return_value = model_id
        host.model.return_value.objects.return_value = [obj]
        self.body = storage / pa_controller.BODY_NAME
        self.tower_body = self.body.read_bytes()
        self.source = storage.parent / "Metadata" / f".{os.getpid()}.0.gcode"
        self.source.parent.mkdir()
        self.source.write_bytes(ORIGINAL)
        self.finished = SimpleNamespace(id=str(model_id), code="ok", msg=str(self.source))
        self.complete = SimpleNamespace(id=str(model_id), code="ok", msg="")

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
    request: pytest.FixtureRequest,
) -> Preview:
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(sys, "executable", str(storage.parent / "OrcaSlicer"))
    launch = Mock()
    monkeypatch.setattr("subprocess.Popen", launch)
    job = Preview(storage, host, launch)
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
    assert job.body.read_bytes() == job.tower_body
    result = job.export()
    assert result.count(b";LAYER_CHANGE") == 165
    assert result.count(b"SET_PRESSURE_ADVANCE ADVANCE=") == 11
    assert START in result
    assert END in result


def test_preview_preference_survives_reload_and_can_be_disabled_before_completion(
    job: Preview,
) -> None:
    assert preference()["enabled"]
    disabled = False
    with patch.object(Path, "unlink", side_effect=PermissionError):
        failed = preference(enabled=disabled)
    assert failed["failed"]
    assert failed["enabled"]
    job.page.on_lifecycle_event(orca.LifecycleEvent.GCodeExportFinished, job.finished)
    assert preference(enabled=disabled)["enabled"] is disabled
    assert preference()["enabled"] is disabled
    job.host.preset_bundle.assert_not_called()
    job.page.on_lifecycle_event(orca.LifecycleEvent.SlicingJobComplete, job.complete)
    job.launch.assert_not_called()
    assert job.body.exists()


def test_slice_preview_keeps_the_editor_slice_and_one_shot_export(
    job: Preview,
    orca_data_dir: Path,
) -> None:
    replies = len(job.messages)
    with ThreadPoolExecutor(1) as worker:
        worker.submit(
            job.page.on_lifecycle_event,
            orca.LifecycleEvent.GCodeExportFinished,
            job.finished,
        ).result()
    job.host.model.assert_not_called()
    assert len(job.messages) == replies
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
    assert START in preview
    assert END in preview
    assert MODEL_MOVE not in preview
    assert job.source.read_bytes() == ORIGINAL
    assert job.body.read_bytes() == job.tower_body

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
    assert job.body.read_bytes() == job.tower_body


def test_reslice_leaves_the_open_viewer_intact_until_it_exits(job: Preview) -> None:
    job.slice()
    preview = Path(job.launch.call_args.args[0][-1])
    new_start = b"PRINT_START BED=70\r\n"
    job.source.write_bytes(ORIGINAL.replace(START, new_start))
    job.launch.return_value.poll.return_value = None
    job.slice()
    job.host.ui.push_notification.assert_called_once()
    job.launch.assert_called_once()
    assert START in preview.read_bytes()
    job.launch.return_value.poll.return_value = 0
    job.slice()
    assert job.launch.call_count == 2
    assert new_start in preview.read_bytes()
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


@pytest.mark.parametrize("source", [ORIGINAL, b"G28\n"], ids=["denied", "missing-markers"])
def test_preview_failures_keep_the_slice_and_pending_job(job: Preview, source: bytes) -> None:
    job.source.write_bytes(source)
    job.launch.side_effect = PermissionError("denied")
    job.slice()
    assert job.launch.call_count == int(source == ORIGINAL)
    job.host.ui.push_notification.assert_called_once()
    assert job.source.read_bytes() == source
    assert job.body.read_bytes() == job.tower_body


def test_retraction_slice_preview_uses_its_prepared_body(
    storage: Path,
    host: Mock,
    monkeypatch: pytest.MonkeyPatch,
    orca_data_dir: Path,
) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(sys, "executable", str(storage.parent / "OrcaSlicer"))
    launch = Mock()
    monkeypatch.setattr("subprocess.Popen", launch)
    enabled = True
    assert retraction_preference(enabled=enabled)["enabled"] is enabled

    router = View(CalibratorsPage())
    route = router.send("open", key="retraction")
    overrides = {"bed_temperature_c": BED_TEMPERATURE_C}
    with (
        patch.object(sys, "platform", "win32"),
        patch.object(retraction_controller, "open_in_current_orca"),
    ):
        result = router.send(
            "route_message",
            route_id=route["route_id"],
            payload={"type": "generate", "overrides": overrides},
        )["payload"]
    assert result["type"] == "wizard_done"
    placeholder = Path(result["path"])
    obj = SimpleNamespace(
        name=placeholder.name,
        input_file=str(placeholder),
        instance_count=lambda: 1,
    )
    host.reset_mock()
    host.app_info.return_value = {"mode": "editor", "version": "2.5.3"}
    model_id = 7
    host.model.return_value.id.return_value = model_id
    host.model.return_value.objects.return_value = [obj]
    body = storage / retraction_controller.BODY_NAME
    body_bytes = body.read_bytes()
    source = storage.parent / "Metadata" / f".{os.getpid()}.0.gcode"
    source.parent.mkdir()
    source.write_bytes(ORIGINAL)
    finished = SimpleNamespace(id=str(model_id), code="ok", msg=str(source))
    complete = SimpleNamespace(id=str(model_id), code="ok", msg="")

    router.page.on_lifecycle_event(orca.LifecycleEvent.GCodeExportFinished, finished)
    router.page.on_lifecycle_event(orca.LifecycleEvent.SlicingJobComplete, complete)

    launch.assert_called_once()
    executable, flag, data, preview_name = launch.call_args.args[0]
    assert (executable, flag) == (sys.executable, "--datadir")
    assert Path(data) == orca_data_dir
    preview = Path(preview_name)
    assert preview.parent == storage / "retraction-preview"
    assert preview.name == "K3D-RETRACTION-PREVIEW-ONLY.gcode"
    preview_bytes = preview.read_bytes()
    assert preview_bytes.count(b"; generated by K3D Retraction calibrator") == 1
    assert b"; Mode: normal" in preview_bytes
    assert b"G1 E-" in preview_bytes
    assert b";TYPE:Outer wall" in preview_bytes
    assert START in preview_bytes
    assert END in preview_bytes
    assert MODEL_MOVE not in preview_bytes
    assert source.read_bytes() == ORIGINAL
    assert body.read_bytes() == body_bytes

    exported = source.with_suffix(".gcode.pp")
    exported.write_bytes(ORIGINAL)
    MaxFlowratePipeline().execute(Mock(step="psGCodePostProcess", gcode_path=str(exported)))
    assert exported.read_bytes() == preview_bytes
    assert not body.exists()
