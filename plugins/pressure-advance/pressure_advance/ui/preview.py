"""Show the calibrated PA slice in a second, independent OrcaSlicer window."""

import os
from pathlib import Path
import re
import subprocess
from tempfile import NamedTemporaryFile
import threading

import orca

from ...common.locale import built_in_language, host_locale
from ...common.preview import open_in_separate_preview
from ...max_flowrate.gcode.slicer import splice
from ...max_flowrate.pipeline import MaxFlowratePipeline, find_pending_body
from .controller import AUTO_PREVIEW_FLAG, BODY_NAME, CATALOGS, SESSION, PressureAdvanceController


class PressureAdvancePreview:
    """Pair the worker's file event with the editor's slice completion across catalog tabs."""

    def __init__(self) -> None:
        self._slice: tuple[str, Path] | None = None
        self._viewer: subprocess.Popen | None = None

    def on_lifecycle_event(self, event: object, context: object) -> None:
        """Only copy values on the worker. Even reading the slice can prompt for permission."""
        events = getattr(orca, "LifecycleEvent", None)
        if context is None or not hasattr(events, "GCodeExportFinished"):
            return
        if event in (events.SliceStarted, events.GCodeExportStarted, events.ProjectClosed, events.NewProject):
            self._slice = None
        elif event == events.GCodeExportFinished:
            self._slice = None
            if context.code == orca.LifecycleEvtCode.Ok and context.id and context.msg:
                path = Path(context.msg)
                # PartPlate::get_tmp_gcode_path. Never read an export destination or a .pp file.
                if (path.is_absolute() and path.parent.name == "Metadata"
                        and re.fullmatch(rf"\.{os.getpid()}\.\d+\.gcode", path.name)):
                    self._slice = (str(context.id), path)
        elif event == events.SlicingJobComplete:
            result, self._slice = self._slice, None
            if (not result or context.code != orca.LifecycleEvtCode.Ok or result[0] != str(context.id)
                    or threading.current_thread() is not threading.main_thread()):
                return
            try:
                self._preview(*result)
            except (OSError, RuntimeError, ValueError) as error:
                MaxFlowratePipeline.log(f"PA preview failed: {error}")
                self._warn("preview.failed")

    def _preview(self, model_id: str, source: Path) -> None:
        """Check the local opt-in before accessing the slice or pending PA body."""
        storage = Path(orca.host.plugin.storage())
        if not (storage / AUTO_PREVIEW_FLAG).is_file():
            return
        body = storage / BODY_NAME
        if not body.is_file() or find_pending_body() != body:
            return
        info = orca.host.app_info()
        if info.get("mode") != "editor":
            return
        model = orca.host.model()
        objects = model.objects()
        if str(model.id()) != model_id or len(objects) != 1 or not PressureAdvanceController.pipeline_ready():
            return
        obj = objects[0]
        placeholder = Path(obj.input_file)
        if (placeholder.parent != storage or not placeholder.match("k3d_pa_*.3mf")
                or obj.name != placeholder.name or obj.instance_count() != 1):
            return
        if self._viewer is not None and self._viewer.poll() is None:
            self._warn("preview.open")
            return

        with source.open(encoding="utf-8", newline="") as stream, body.open(encoding="utf-8", newline="") as tower:
            completed = splice(stream.read(), tower.read())

        # The editor would close the project on opening G-code. Give the viewer its
        # own instance lock. Orca manages all settings in this private directory.
        data = storage / "pa-preview"
        data.mkdir(exist_ok=True)
        if data.is_symlink():
            raise ValueError("Expected a private preview directory")
        preview = data / "K3D-PA-PREVIEW-ONLY.gcode"
        # Never truncate a file a viewer from an earlier editor session could still map.
        copy = NamedTemporaryFile("w", dir=data, encoding="utf-8", newline="", delete=False)
        try:
            with copy:
                copy.write(completed)
            Path(copy.name).replace(preview)
        finally:
            Path(copy.name).unlink(missing_ok=True)
        self._viewer = open_in_separate_preview(preview, data)

    @staticmethod
    def _warn(key: str) -> None:
        """Explain why there is no new preview without interrupting the export."""
        language, _ = host_locale(orca.host, None)
        catalog = SESSION.form_state.get("catalog", CATALOGS[built_in_language(language)])
        orca.host.ui.push_notification(orca.host.ui.NotificationLevel.WarningNotificationLevel, catalog[key])
