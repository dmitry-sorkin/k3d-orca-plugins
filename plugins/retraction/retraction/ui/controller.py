"""Guide the user through the preparation steps of the retraction test."""

import sys
from collections.abc import Callable
from dataclasses import dataclass, replace
from decimal import Decimal
from math import ceil, isfinite
from pathlib import Path
from typing import Any

import orca

from ...common.assets import CalculatorView
from ...common.calibrator import CalibrationNote, CalibrationOutput, ResultTable
from ...common.compat import override
from ...common.errors import CalibrationError
from ...common.forms import Values
from ...common.geometry import bounds
from ...common.live_profiles import current_profiles
from ...common.locale import load_catalogs
from ...common.orca_workspace import resolve_workspace
from ...common.pipeline import find_pending_body
from ...common.placeholder import write_placeholder
from ...common.preview import open_in_current_orca, queue_macos_3mf
from ...common.profiles import OrcaSnapshot
from ...common.session import CalibrationSession
from ...common.slicer import bind_filament_slot
from ...common.translations import format_message
from ...common.wizard import WizardController
from ..domain.calibration import Plan, Settings, make_plan
from ..gcode.renderer import render_body
from ..integration.orca_settings import read_retraction_snapshot
from ..parameters import FIELDS, settings_and_bed

VIEW = CalculatorView(Path(__file__).with_name("assets"), wizard=True)
"""Wizard page shipped by this calibrator instead of the shared form."""

CATALOGS = load_catalogs(Path(__file__).with_name("i18n"))
"""English and Russian text for the retraction form."""

SESSION = CalibrationSession(FIELDS)
"""One retraction draft across the catalog and dedicated tab."""

BODY_NAME = "retraction_body.gcode"
"""Body this calibrator arms for the next exported plate."""

AUTO_PREVIEW_FLAG = "retraction_auto_preview.enabled"
"""An opt-in marker in local plugin storage, shared by all printers and materials."""


def retraction_model_name(settings: Settings, segment_count: int) -> str:
    """Return the placeholder name for a retraction sweep.

    Lengths and speeds are listed in millimetres and millimetres per second,
    with the segment count at the end. The throwaway suffix must stay last:
    Orca trims the exported name at its last dot.
    """
    return (
        f"k3d_rct_{settings.retract_length_bottom_mm:g}-{settings.retract_length_top_mm:g}mm"
        f"_{settings.retract_speed_bottom_mm_s:g}-{settings.retract_speed_top_mm_s:g}mms"
        f"_x{segment_count}.3mf"
    )


@dataclass(frozen=True)
class _PendingImport:
    """Keep the original plan in memory while Orca processes the file-open event."""

    path: Path
    body: str
    slot: int
    revision: str


def _footprint(settings: Settings, plan: Plan) -> tuple[float, float, float, float]:
    """Enclose both rafts and the purge path, including bead widths."""
    paths = (plan.purge, plan.left_tower.raft, plan.right_tower.raft)
    points = tuple(point for path in paths for point in path)
    padding_mm = max(plan.raft_line_width_mm, settings.first_layer_line_width_mm) / 2
    envelope = bounds(points, padding_mm)
    return envelope.min_x, envelope.min_y, envelope.max_x, envelope.max_y


def _placeholder_height(snapshot: OrcaSnapshot, settings: Settings, plan: Plan) -> float:
    """Round the tower height up to a full process layer for the placeholder."""
    tower_height = (
        Decimal(str(settings.layer_height_mm)) * plan.layers_per_segment * len(plan.segments)
    )
    height = tower_height
    if "initial_layer_print_height" in snapshot.values and "layer_height" in snapshot.values:
        first = Decimal(str(snapshot.values["initial_layer_print_height"][0]))
        layer = Decimal(str(snapshot.values["layer_height"][0]))
        height = first + max(0, ceil((height - first) / layer)) * layer
    return float(height)


class RetractionController(WizardController):
    """Resolve Orca settings and publish a retraction plan and body."""

    fields = FIELDS
    catalogs = CATALOGS
    methodology_url = "https://k3d.tech/calibrations/retractions/"
    body_name = BODY_NAME
    refresh_filament_count = True

    def __init__(
        self,
        post_message: Callable[[dict[str, Any]], None],
        session: CalibrationSession | None = None,
    ) -> None:
        super().__init__(post_message, SESSION if session is None else session)
        self.placeholder_height_mm = 0.0
        """Height Orca uses to expand max_layer_z in the machine end G-code."""
        self._pending_import: _PendingImport | None = None

    @staticmethod
    @override
    def get_ui() -> str:
        """Assemble the wizard page from this calibrator's packaged assets."""
        return VIEW.document()

    @override
    def current_snapshot(self) -> OrcaSnapshot:
        """Read the filament chosen on the page and its mapped tool."""
        return read_retraction_snapshot(
            current_profiles(),
            filament_index=self.session.filament_index,
        )

    # --- preparation checks -------------------------------------------------

    @property
    def waiting_for_model(self) -> bool:
        """Keep receiving ObjectAdded while another calculator is visible."""
        return self._pending_import is not None

    @override
    def on_lifecycle_event(self, event: Any, context: Any) -> None:
        """Verify the macOS import before arming, then refresh the indicator."""
        if self._pending_import and event == orca.LifecycleEvent.ObjectAdded:
            self._finish_import(self._pending_import)
            return
        super().on_lifecycle_event(event, context)

    @override
    def _reset_job(self) -> None:
        if self.waiting_for_model:
            # Cancelling an import must not delete another job prepared in the meantime.
            self._pending_import = None
        else:
            self.reset_preparation()
        self._report_preparation()

    @override
    def _handle_wizard_action(self, action: str, message: dict[str, Any]) -> bool:
        if action != "preview_preference":
            return False
        self._preview_preference(message.get("enabled"))
        return True

    def _preview_preference(self, enabled: Any) -> None:
        """Read the preference, or persist an explicit boolean and report the saved state."""
        flag = Path(orca.host.plugin.storage()) / AUTO_PREVIEW_FLAG
        failed = False
        try:
            if enabled is True:
                flag.touch()
            elif enabled is False:
                flag.unlink(missing_ok=True)
        except OSError:
            failed = True
        self.post_message(
            {"type": "preview_preference", "enabled": flag.is_file(), "failed": failed},
        )

    # --- calculation and publishing -----------------------------------------

    @override
    def require_empty_project(self, catalog: dict[str, str]) -> bool:  # noqa: ARG002 - preserve the callback signature and keyword names
        """Let confirm_ready report occupied plates through the wizard."""
        return True

    @staticmethod
    @override
    def localized_error(error: CalibrationError, catalog: dict[str, str]) -> dict[str, Any]:
        """Identify missing profile settings even when the wizard hides the field."""
        if error.key == "error.required" and error.field == "firmware":
            error = CalibrationError("error.firmware", error.field)
        elif error.key == "error.required" and error.field:
            field = catalog.get(f"field.{error.field}", error.field)
            return {
                "field": error.field,
                "message": format_message(catalog, "error.field_required", field=field),
            }
        return WizardController.localized_error(error, catalog)

    @override
    def build_output(self, values: Values, snapshot: OrcaSnapshot) -> CalibrationOutput:
        """Return actual retraction values for every segment from bottom to top."""
        inputs = settings_and_bed(values)
        settings = inputs.settings
        bed = inputs.bed
        if settings.firmware != snapshot.values.get("firmware", (None, ""))[0]:
            raise CalibrationError("error.firmware", "firmware")
        if (
            settings.pressure_advance is not None
            and settings.firmware == "rrf"
            and snapshot.tool_index != 0
        ):
            raise CalibrationError("error.rrf_tool", "apply_pressure_advance")
        workspace = resolve_workspace(snapshot, bed, settings.printable_height_mm)
        if isfinite(workspace.maximum_z_mm):
            settings = replace(settings, printable_height_mm=workspace.maximum_z_mm)
        plan = make_plan(settings, workspace.bed)
        body = render_body(
            settings,
            plan,
            tool_index=snapshot.tool_index,
            filament_index=snapshot.filament_index,
            workspace=workspace,
            tool_count=len(snapshot.tool_diameters),
        )
        body = bind_filament_slot(body, snapshot.filament_index + 1)
        self.footprint = _footprint(settings, plan)
        self.placeholder_height_mm = _placeholder_height(snapshot, settings, plan)
        self.model_name = retraction_model_name(settings, len(plan.segments))
        self.extruder_slot = snapshot.filament_index + 1
        rows = tuple(
            (
                segment.number,
                segment.first_z_mm,
                segment.retract_length_mm,
                segment.retract_speed_mm_s,
            )
            for segment in reversed(plan.segments)
        )
        speed_and_length = ResultTable(("segment", "z", "retract_length", "retract_speed"), rows)
        first, last = plan.segments[0], plan.segments[-1]
        prefix = f"K3D_Retraction_{first.retract_length_mm:g}-{last.retract_length_mm:g}mm"
        warnings: tuple[CalibrationNote, ...] = ()
        if (
            settings.retract_length_bottom_mm != settings.retract_length_top_mm
            and settings.retract_speed_bottom_mm_s != settings.retract_speed_top_mm_s
        ):
            warnings = (
                CalibrationNote(
                    "warning.separate_length_speed",
                    {},
                    blocking=False,
                ),
            )
        return CalibrationOutput(body, prefix, speed_and_length, warnings=warnings)

    @override
    def publish_job(self, output: CalibrationOutput, catalog: dict[str, str]) -> None:
        """Place the placeholder. On macOS wait for the import before arming."""
        if not self.confirm_ready(catalog):
            return
        if sys.platform == "darwin" and (self.waiting_for_model or find_pending_body() is not None):
            raise CalibrationError("wizard.import.pending")
        storage = Path(orca.host.plugin.storage())
        if self.footprint is None or not self.model_name:
            raise RuntimeError("The calibration footprint is unknown")
        placeholder = write_placeholder(
            storage,
            self.model_name,
            self.footprint,
            extruder_slot=self.extruder_slot,
            height_mm=self.placeholder_height_mm,
        )
        if sys.platform == "darwin":
            self._pending_import = _PendingImport(
                placeholder,
                output.gcode,
                self.extruder_slot,
                self.session.form_state["settings_revision"],
            )
            try:
                queue_macos_3mf(placeholder)
                key = "wizard.import.wait"
            except (AttributeError, ImportError, OSError, RuntimeError) as error:
                self.log_action(f"Local import unavailable: {error}")
                key = "wizard.import.manual"
            self.post_message(
                {
                    "type": "wizard_import",
                    "waiting": True,
                    "message": format_message(catalog, key),
                    "hint": str(placeholder),
                },
            )
            return
        (storage / BODY_NAME).write_text(output.gcode, encoding="utf-8", newline="\n")
        try:
            open_in_current_orca(placeholder)
        except (OSError, RuntimeError):
            self._report_ready(placeholder, catalog, manual=True)
            return
        self._report_ready(placeholder, catalog)

    def _finish_import(self, job: _PendingImport) -> None:
        """Consume the first ObjectAdded once, including mismatches and failed reads."""
        self._pending_import = None
        catalog = self.session.form_state["catalog"]
        try:
            objects = orca.host.model().objects()
            if (
                len(objects) != 1
                or Path(objects[0].input_file) != job.path
                or objects[0].name != job.path.name
                or objects[0].instance_count() != 1
                or objects[0].volume_count() != 1
                or objects[0].volume(0).extruder_id() != job.slot
                or not self.pipeline_ready()
                or self.current_snapshot().revision() != job.revision
                or find_pending_body() is not None
            ):
                raise RuntimeError("Unexpected calibration model, profile or pending job")
            body = job.path.parent / BODY_NAME
            staged = body.with_suffix(".tmp")
            staged.write_text(job.body, encoding="utf-8", newline="\n")
            staged.replace(body)
        except Exception as error:  # noqa: BLE001 - isolate native host failures at the WebView boundary
            self.log_action(f"Import check failed: {error}")
            self.post_message(
                {
                    "type": "wizard_import",
                    "waiting": False,
                    "message": format_message(catalog, "wizard.import.failed"),
                },
            )
            return
        self._report_ready(job.path, catalog)
