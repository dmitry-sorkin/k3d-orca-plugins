"""Show the calibrated PA slice in a second, independent OrcaSlicer window."""

import json
import os
import re
import threading
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, Any

import orca

from ...common.locale import built_in_language, host_locale
from ...common.pipeline import CalibrationPipeline, find_pending_body
from ...common.preview import open_in_separate_preview
from ...common.slicer import splice
from .controller import AUTO_PREVIEW_FLAG, BODY_NAME, CATALOGS, SESSION, PressureAdvanceController

if TYPE_CHECKING:
    import subprocess


def _orca_data_dir(storage: Path) -> Path:
    """Return the host data directory from the documented plugin storage layout."""
    if (
        not storage.is_absolute()
        or storage.parent.name != "plugin_data"
        or storage.parent.parent.name != "orca_plugins"
    ):
        raise ValueError("Unexpected OrcaSlicer plugin storage layout")
    return storage.parents[2]


def _single_instance_enabled(data_dir: Path) -> bool:
    """Read the host's saved single-instance preference."""
    try:
        with (data_dir / "OrcaSlicer.conf").open(encoding="utf-8") as stream:
            config = json.load(stream)
    except (OSError, ValueError):
        return False
    return isinstance(config, dict) and config.get("single_instance") is True


def _matches_placeholder(model_id: str, storage: Path) -> bool:
    """Only preview the prepared PA model in the current editor."""
    if orca.host.app_info().get("mode") != "editor":
        return False
    model = orca.host.model()
    objects = model.objects()
    if (
        str(model.id()) != model_id
        or len(objects) != 1
        or not PressureAdvanceController.pipeline_ready()
    ):
        return False
    obj = objects[0]
    placeholder = Path(obj.input_file)
    return (
        placeholder.parent == storage
        and placeholder.match("k3d_pa_*.3mf")
        and obj.name == placeholder.name
        and obj.instance_count() == 1
    )


class PressureAdvancePreview:
    """Pair the worker's file event with the editor's slice completion across catalog tabs."""

    def __init__(self) -> None:
        self._slice: tuple[str, Path] | None = None
        self._viewer: subprocess.Popen[bytes] | None = None

    def on_lifecycle_event(self, event: Any, context: Any) -> None:
        """Only copy values on the worker. Even reading the slice can prompt for permission."""
        events = getattr(orca, "LifecycleEvent", None)
        if events is None or context is None or not hasattr(events, "GCodeExportFinished"):
            return
        if event in (
            events.SliceStarted,
            events.GCodeExportStarted,
            events.ProjectClosed,
            events.NewProject,
        ):
            self._slice = None
        elif event == events.GCodeExportFinished:
            self._slice = None
            if context.code == orca.LifecycleEvtCode.Ok and context.id and context.msg:
                path = Path(context.msg)
                # PartPlate::get_tmp_gcode_path. Never read an export destination or a .pp file.
                if (
                    path.is_absolute()
                    and path.parent.name == "Metadata"
                    and re.fullmatch(rf"\.{os.getpid()}\.\d+\.gcode", path.name)
                ):
                    self._slice = (str(context.id), path)
        elif event == events.SlicingJobComplete:
            result, self._slice = self._slice, None
            if (
                not result
                or context.code != orca.LifecycleEvtCode.Ok
                or result[0] != str(context.id)
                or threading.current_thread() is not threading.main_thread()
            ):
                return
            try:
                self._preview(*result)
            except (OSError, RuntimeError, ValueError) as error:
                CalibrationPipeline.log(f"PA preview failed: {error}")
                self._warn("preview.failed")

    def _preview(self, model_id: str, source: Path) -> None:
        """Check the local opt-in before accessing the slice or pending PA body."""
        storage = Path(orca.host.plugin.storage())
        if not (storage / AUTO_PREVIEW_FLAG).is_file():
            return
        body = storage / BODY_NAME
        if not body.is_file() or find_pending_body() != body:
            return
        if not _matches_placeholder(model_id, storage):
            return
        if self._viewer is not None and self._viewer.poll() is None:
            self._warn("preview.open")
            return

        data_dir = _orca_data_dir(storage)
        if _single_instance_enabled(data_dir):
            self._warn("preview.single_instance")
            return

        with (
            source.open(encoding="utf-8", newline="") as stream,
            body.open(encoding="utf-8", newline="") as tower,
        ):
            completed = splice(stream.read(), tower.read())

        # The editor would close the project on opening G-code. Start a second
        # process with the same data directory so its profiles and settings match.
        preview_dir = storage / "pa-preview"
        preview_dir.mkdir(exist_ok=True)
        if preview_dir.is_symlink():
            raise ValueError("Expected a private preview directory")
        preview = preview_dir / "K3D-PA-PREVIEW-ONLY.gcode"
        # Never truncate a file a viewer from an earlier editor session could still map.
        with NamedTemporaryFile(
            "w",
            dir=preview_dir,
            encoding="utf-8",
            newline="",
            delete=False,
        ) as copy:
            staged = Path(copy.name)
            try:
                copy.write(completed)
            except OSError:
                copy.close()
                staged.unlink(missing_ok=True)
                raise
        try:
            staged.replace(preview)
        finally:
            staged.unlink(missing_ok=True)
        self._viewer = open_in_separate_preview(preview, data_dir)

    @staticmethod
    def _warn(key: str) -> None:
        """Explain why there is no new preview without interrupting the export."""
        language = host_locale(orca.host, None).language
        catalog = SESSION.form_state.get("catalog", CATALOGS[built_in_language(language)])
        orca.host.ui.push_notification(
            orca.host.ui.NotificationLevel.WarningNotificationLevel,
            catalog[key],
        )
