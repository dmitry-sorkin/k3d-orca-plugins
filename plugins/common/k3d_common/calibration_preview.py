"""Open a completed calibration slice in a second OrcaSlicer window."""

import json
import os
import re
import threading
from collections.abc import Callable, Mapping
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, Any

import orca

from .locale import built_in_language, host_locale
from .pipeline import CalibrationPipeline, find_pending_body
from .preview import open_in_separate_preview
from .session import CalibrationSession
from .slicer import splice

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


class CalibrationPreview:
    """Pair a slice export with a calibrator's prepared body and placeholder."""

    def __init__(
        self,
        *,
        auto_preview_flag: str,
        body_name: str,
        placeholder_pattern: str,
        preview_directory: str,
        preview_file_name: str,
        log_label: str,
        pipeline_ready: Callable[[], bool],
        catalogs: Mapping[str, dict[str, str]],
        session: CalibrationSession,
    ) -> None:
        self._auto_preview_flag = auto_preview_flag
        self._body_name = body_name
        self._placeholder_pattern = placeholder_pattern
        self._preview_directory = preview_directory
        self._preview_file_name = preview_file_name
        self._log_label = log_label
        self._pipeline_ready = pipeline_ready
        self._catalogs = catalogs
        self._session = session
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
                CalibrationPipeline.log(f"{self._log_label} preview failed: {error}")
                self._warn("preview.failed")

    def _matches_placeholder(self, model_id: str, storage: Path) -> bool:
        """Only preview the prepared calibration model in the current editor."""
        if orca.host.app_info().get("mode") != "editor":
            return False
        model = orca.host.model()
        objects = model.objects()
        if str(model.id()) != model_id or len(objects) != 1 or not self._pipeline_ready():
            return False
        obj = objects[0]
        placeholder = Path(obj.input_file)
        return (
            placeholder.parent == storage
            and placeholder.match(self._placeholder_pattern)
            and obj.name == placeholder.name
            and obj.instance_count() == 1
        )

    def _preview(self, model_id: str, source: Path) -> None:
        """Check the local opt-in before accessing the slice or pending body."""
        storage = Path(orca.host.plugin.storage())
        if not (storage / self._auto_preview_flag).is_file():
            return
        body = storage / self._body_name
        if not body.is_file() or find_pending_body() != body:
            return
        if not self._matches_placeholder(model_id, storage):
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
        preview_dir = storage / self._preview_directory
        preview_dir.mkdir(exist_ok=True)
        if preview_dir.is_symlink():
            raise ValueError("Expected a private preview directory")
        preview = preview_dir / self._preview_file_name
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

    def _warn(self, key: str) -> None:
        """Explain why there is no new preview without interrupting the export."""
        language = host_locale(orca.host, None).language
        catalog = self._session.form_state.get(
            "catalog",
            self._catalogs[built_in_language(language)],
        )
        orca.host.ui.push_notification(
            orca.host.ui.NotificationLevel.WarningNotificationLevel,
            catalog[key],
        )
