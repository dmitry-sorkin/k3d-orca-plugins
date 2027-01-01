"""Guide the user through the five preparation steps of the Pressure Advance test."""

import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from decimal import Decimal
from math import ceil, inf, isfinite
from pathlib import Path
from typing import Any

import orca

from ...common.assets import CalculatorView
from ...common.calibrator import CalibrationNote, CalibrationOutput, ResultTable
from ...common.compat import override
from ...common.errors import CalibrationError
from ...common.firmware import pressure_advance_value
from ...common.forms import Values
from ...common.live_profiles import current_profiles
from ...common.locale import load_catalogs
from ...common.orca_workspace import resolve_workspace
from ...common.pipeline import find_pending_body
from ...common.placeholder import write_placeholder
from ...common.preview import open_in_current_orca, queue_macos_3mf
from ...common.profiles import OrcaSnapshot
from ...common.session import CalibrationSession
from ...common.slicer import SliceTarget, bind_filament_slot
from ...common.translations import format_message
from ...common.wizard import WizardController
from ..domain.calibration import Goal, Plan, Settings, make_plan, rounded
from ..gcode.renderer import render_body
from ..integration.orca_settings import FLOW_LIMIT_KEY, read_pa_snapshot
from ..parameters import FIELDS, settings_and_bed

VIEW = CalculatorView(Path(__file__).with_name("assets"), wizard=True)
"""Wizard page shipped by this calibrator instead of the shared form."""

CATALOGS = load_catalogs(Path(__file__).with_name("i18n"))
"""English and Russian text for the pressure advance form."""

SESSION = CalibrationSession(FIELDS)
"""One Pressure Advance draft across the catalog and dedicated tab."""

BODY_NAME = "pressure_advance_body.gcode"
"""Body this calibrator arms for the next exported plate."""

AUTO_PREVIEW_FLAG = "pa_auto_preview.enabled"
"""An opt-in marker in local plugin storage, shared by all printers and materials."""

GOAL_SUFFIX = {Goal.ACCELERATION: "accel", Goal.FLOW: "flowrate", Goal.SMOOTH_TIME: "smoothing"}
"""Goal names used in the placeholder model name."""


def pa_model_name(settings: Settings) -> str:
    """Return the placeholder name for a pressure advance frame.

    The base part is the swept coefficient range with its per-segment step; an
    extra goal appends its own name and the range it sweeps, for example
    ``k3d_pa_0-0.1_d0.01_accel_500-2000``.
    """
    name = f"k3d_pa_{settings.pa_start:g}-{settings.pa_end:g}_d{settings.pa_step:g}"
    suffix = GOAL_SUFFIX.get(settings.goal)
    low, high = settings.goal_start, settings.goal_end
    if suffix and low is not None and high is not None:
        name += f"_{suffix}_{low:g}-{high:g}"
    # The throwaway suffix must be last: Orca trims the exported name at its last dot.
    return name + ".3mf"


@dataclass(frozen=True)
class _PendingImport:
    """Keep the original plan in memory while Orca processes the file-open event."""

    path: Path
    body: str
    slot: int
    revision: str


def _segment_table(settings: Settings, plan: Plan) -> ResultTable:
    def range_text(first: float, last: float) -> str:
        return f"{pressure_advance_value(first)}–{pressure_advance_value(last)}"

    def list_text(values: Iterable[float]) -> str:
        return ", ".join(pressure_advance_value(value) for value in values)

    if settings.goal == Goal.SMOOTH_TIME:
        smooth_time = list_text(face.goal_value for face in plan.faces)
    elif settings.firmware == "klipper":
        smooth_time = pressure_advance_value(settings.smooth_time_s)
    else:
        smooth_time = "—"
    extra_column = {Goal.ACCELERATION: "acceleration", Goal.FLOW: "goal_flow"}.get(settings.goal)
    columns = [
        "segment",
        "pa",
        "smooth_time",
    ]
    if extra_column:
        columns.append(extra_column)
    columns.append("height")
    face_values = list_text(face.goal_value for face in plan.faces) if extra_column else None
    rows = []
    for index, segment in enumerate(plan.segments):
        if index + 1 < len(plan.segments):
            end_z = plan.segments[index + 1].first_z_mm - plan.layer_height_mm
        else:
            end_z = segment.first_z_mm + (plan.layers_per_segment - 1) * plan.layer_height_mm
        row = [
            segment.number,
            pressure_advance_value(segment.coefficient),
            smooth_time,
        ]
        if face_values is not None:
            row.append(face_values)
        row.append(range_text(segment.first_z_mm, end_z))
        rows.append(tuple(row))
    return ResultTable(tuple(columns), tuple(rows))


def _flow_warnings(plan: Plan, limit: float | None) -> tuple[CalibrationNote, ...]:
    """Compare at the precision of the four commanded face flows in the G-code."""
    peak = rounded(max(face.commanded_flow_mm3_s for face in plan.faces), 3)
    if limit is None or peak <= limit:
        return ()
    values = {"peak": f"{peak:g}", "limit": f"{limit:g}"}
    return (CalibrationNote("result.bambu_flow_limit", values),)


def _bind_body_tool(settings: Settings, body: str, filament_slot: int) -> str:
    """Bind non-Bambu bodies for final slice-time tool resolution."""
    if settings.firmware == "bambu":
        return body
    return bind_filament_slot(body, filament_slot)


class PressureAdvanceController(WizardController):
    """Resolve Orca settings and publish a Pressure Advance plan and body."""

    methodology_url = "https://k3d.tech/calibrations/la/"
    body_name = BODY_NAME
    fields = FIELDS
    catalogs = CATALOGS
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
        """Read the filament chosen on the page and its mapped machine limits."""
        return read_pa_snapshot(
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
        """Report segment coefficients and the actual settings of the four faces."""
        inputs = settings_and_bed(values)
        settings = inputs.settings
        bed = inputs.bed
        # Firmware is a profile setting, never an editable PA wizard input.
        if settings.firmware != snapshot.values.get("firmware", (None, ""))[0]:
            raise CalibrationError("error.firmware", "firmware")
        if settings.firmware == "rrf" and snapshot.tool_index != 0:
            raise CalibrationError("error.rrf_tool")
        workspace = resolve_workspace(snapshot, bed, settings.printable_height_mm)
        if isfinite(workspace.maximum_z_mm):
            settings = replace(settings, printable_height_mm=workspace.maximum_z_mm)
        profile_limits = snapshot.values
        speed_limits = tuple(
            profile_limits.get(f"machine_max_speed_{axis}", (inf, ""))[0] for axis in "xy"
        )
        print_acceleration_limit = profile_limits.get(
            "machine_max_acceleration_extruding",
            (inf, ""),
        )[0]
        acceleration_limits = tuple(
            min(
                print_acceleration_limit,
                profile_limits.get(f"machine_max_acceleration_{axis}", (inf, ""))[0],
            )
            for axis in "xy"
        )
        plan = make_plan(
            settings,
            workspace.bed,
            axis_speed_limits_mm_s=speed_limits,
            axis_acceleration_limits_mm_s2=acceleration_limits,
        )
        # The slicer writes the machine start and end G-code, so only the body
        # that replaces the sliced model motion is rendered here.
        body = _bind_body_tool(
            settings,
            render_body(
                settings,
                plan,
                tool_index=snapshot.tool_index,
                filament_index=snapshot.filament_index,
                workspace=workspace,
                tool_count=snapshot.tool_count,
                filament_count=len(snapshot.filament_names),
            ),
            snapshot.filament_index + 1,
        )
        self.footprint = (
            plan.envelope.min_x,
            plan.envelope.min_y,
            plan.envelope.max_x,
            plan.envelope.max_y,
        )
        # Orca's max_layer_z excludes the printer Z offset. Round up to a full process layer.
        tower_height = (
            Decimal(str(plan.layer_height_mm)) * plan.layers_per_segment * len(plan.segments)
        )
        height = tower_height
        if "initial_layer_print_height" in snapshot.values and "layer_height" in snapshot.values:
            first = Decimal(str(snapshot.values["initial_layer_print_height"][0]))
            layer = Decimal(str(snapshot.values["layer_height"][0]))
            height = first + max(0, ceil((height - first) / layer)) * layer
        self.placeholder_height_mm = float(height)
        self.model_name = pa_model_name(settings)
        self.extruder_slot = snapshot.filament_index + 1

        sections = _segment_table(settings, plan)
        goal_columns = {
            Goal.NONE: "slow_length",
            Goal.SMOOTH_TIME: "smooth_time",
            Goal.ACCELERATION: "acceleration",
            Goal.FLOW: "commanded_flow",
        }
        speed_limited = any(face.reachable_speed_mm_s < face.fast_speed_mm_s for face in plan.faces)
        face_columns = ("face", goal_columns[settings.goal], "slow_speed", "fast_speed")
        if speed_limited:
            face_columns += ("reachable_speed",)
        faces = ResultTable(
            face_columns,
            tuple(
                (
                    "face." + face.name,
                    rounded(face.commanded_flow_mm3_s, 3)
                    if settings.goal == Goal.FLOW
                    else pressure_advance_value(face.goal_value)
                    if settings.goal == Goal.SMOOTH_TIME
                    else face.goal_value,
                    face.slow_speed_mm_s,
                    face.fast_speed_mm_s,
                )
                + (
                    (rounded(min(face.fast_speed_mm_s, face.reachable_speed_mm_s), 3),)
                    if speed_limited
                    else ()
                )
                for face in plan.faces
            ),
        )
        notes = []
        warnings: tuple[CalibrationNote, ...] = ()
        if settings.firmware == "bambu":
            limit = profile_limits.get(FLOW_LIMIT_KEY, (None, ""))[0]
            warnings = _flow_warnings(plan, limit)
            target = SliceTarget(
                self.model_name,
                snapshot.values["firmware"][1],
                snapshot.bambu_model or snapshot.printer_name.strip(),
                self.extruder_slot,
                snapshot.tool_index + 1,
                settings.nozzle_diameter_mm,
                snapshot.filament_names[snapshot.filament_index],
                minimum_height_mm=float(tower_height),
                flow_limit_mm3_s=limit,
            )
            body = target.bind(body)
            notes.append(CalibrationNote("result.bambu_flow_calibration", {}))
            if snapshot.tool_count > 1:
                notes.append(
                    CalibrationNote(
                        "result.bambu_mapping",
                        {"slot": self.extruder_slot, "tool": snapshot.tool_index},
                    ),
                )
        if plan.tower_width_mm > settings.tower_width_mm:
            notes.append(
                CalibrationNote("result.tower_widened", {"width": rounded(plan.tower_width_mm, 2)}),
            )
        if speed_limited:
            notes.append(CalibrationNote("result.speed_unreachable", {}))
        prefix = f"K3D_PA_{plan.segments[0].coefficient:g}-{plan.segments[-1].coefficient:g}_{settings.goal.value}"
        return CalibrationOutput(
            body,
            prefix,
            sections,
            secondary=faces,
            notes=tuple(notes),
            warnings=warnings,
        )

    @override
    def _report_ready(
        self,
        placeholder: Path,
        catalog: dict[str, str],
        *,
        manual: bool = False,
    ) -> None:
        """Bambu applies the pipeline on Slice plate, before the editor shows Preview."""
        snapshot = self.session.snapshot
        if snapshot and snapshot.bambu_model is not None:
            catalog = catalog | {"wizard.generate.hint": catalog["wizard.bambu.hint"]}
        super()._report_ready(placeholder, catalog, manual=manual)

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
