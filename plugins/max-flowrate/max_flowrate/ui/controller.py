"""Connect Max Flowrate planning and rendering to the Orca calculator wizard."""

import base64
from collections.abc import Callable
from pathlib import Path
from typing import Any

import orca

from ...common.assets import CalculatorView
from ...common.calibrator import CalibrationOutput, ResultTable
from ...common.compat import override
from ...common.forms import Values
from ...common.orca_workspace import resolve_workspace
from ...common.placeholder import write_placeholder
from ...common.preview import open_in_current_orca
from ...common.profiles import OrcaSnapshot
from ...common.slicer import bind_filament_slot
from ...common.wizard import WizardController
from ..domain.calibration import make_plan, minimum_fitting_step
from ..gcode.model import model_name
from ..gcode.renderer import render_body
from ..parameters import FIELDS, settings_and_bed
from ..pipeline import PENDING_NAME, pending_path
from .localization import CATALOGS
from .save_dialog import open_text_file, save_png_file, save_text_file
from .session import SESSION, MaxFlowrateSession

VIEW = CalculatorView(Path(__file__).with_name("assets"), wizard=True)
"""Wizard page shipped by this calibrator instead of the shared form."""


ANALYSIS_REPLIES = {
    "save_analysis_csv": "analysis_saved",
    "save_analysis_image": "analysis_image_saved",
    "load_analysis_csv": "analysis_load",
}


def _analysis_file(action: str, message: dict[str, Any]) -> dict[str, str] | None:
    title = str(message.get("title") or "")
    if action == "load_analysis_csv":
        loaded = open_text_file(title)
        return None if loaded is None else {"path": loaded.path, "content": loaded.content}
    content = str(message.get("content") or "")
    if action == "save_analysis_image":
        name = str(message.get("filename") or "k3d_max_flowrate_analysis.png")
        path = save_png_file(name, base64.b64decode(content, validate=True), title)
    else:
        name = str(message.get("filename") or "k3d_max_flowrate_analysis.csv")
        path = save_text_file(name, content, title)
    return None if path is None else {"path": path}


class MaxFlowrateController(WizardController):
    """Guide the user through the five preparation steps of the flow test."""

    methodology_url = "https://k3d.tech/calibrations/max_flowrate/"
    body_name = PENDING_NAME
    fields = FIELDS
    catalogs = CATALOGS
    guidance_field = "flow_step_mm3_s"
    refresh_filament_count = True

    def __init__(
        self,
        post_message: Callable[[dict[str, Any]], None],
        session: MaxFlowrateSession | None = None,
    ) -> None:
        super().__init__(post_message, SESSION if session is None else session)

    @staticmethod
    @override
    def get_ui() -> str:
        """Assemble the wizard page from this calibrator's packaged assets."""
        return VIEW.document()

    # --- preparation checks -------------------------------------------------

    @staticmethod
    @override
    def plate_has_only_placeholder() -> bool:
        """Tell whether the project contains only our own calibration frame."""
        try:
            objects = orca.host.model().objects()
        except Exception:  # noqa: BLE001 - the host may be between projects
            return False
        return bool(objects) and all(
            getattr(item, "name", "").startswith("k3d_max_flowrate_") for item in objects
        )

    def report_preparation(self, message: dict[str, Any]) -> None:
        try:
            empty = self.plate_is_empty()
            own_only = self.plate_has_only_placeholder()
        except Exception:  # noqa: BLE001 - the host may be between projects
            empty = False
            own_only = False
        try:
            ready = self.pipeline_ready()
        except Exception:  # noqa: BLE001 - presets may still be loading
            ready = False
        self.post_message(
            {
                "type": "preparation_state",
                "prepared": self.preparation_ready(),
                "plate": empty,
                "plate_own_only": own_only,
                "pipeline": ready,
                "poll": bool(message.get("poll")),
            },
        )

    @override
    def _handle_wizard_action(self, action: str, message: dict[str, Any]) -> bool:
        if action == "preparation_state":
            self.report_preparation(message)
        elif action in ANALYSIS_REPLIES:
            self._analysis_dialog(action, message)
        else:
            return False
        return True

    def _analysis_dialog(self, action: str, message: dict[str, Any]) -> None:
        """Report cancellation, platform support and file errors consistently."""
        reply: dict[str, Any] = {"type": ANALYSIS_REPLIES[action], "ok": False}
        try:
            result = _analysis_file(action, message)
        except NotImplementedError as error:
            reply.update(unsupported=True, error=str(error))
        except Exception as error:  # noqa: BLE001 - file/dialog failures must reach the page
            reply["error"] = str(error) or type(error).__name__
        else:
            if result is None:
                reply["cancelled"] = True
            else:
                reply.update(result, ok=True)
        self.post_message(reply)

    # --- calculation and publishing -----------------------------------------

    @override
    def build_output(self, values: Values, snapshot: OrcaSnapshot) -> CalibrationOutput:
        """Plan, render and tabulate the flow steps that fit the print bed."""
        inputs = settings_and_bed(values, snapshot)
        settings = inputs.settings
        bed = inputs.bed
        workspace = resolve_workspace(snapshot, bed)
        plan = make_plan(settings, workspace.bed)
        # The slicer writes the machine start and end G-code, so the plugin only
        # renders the test body that replaces the sliced model motion.
        body = render_body(
            settings,
            plan,
            klipper_object_definition=inputs.klipper_object_definition,
            workspace=workspace,
            tool_index=snapshot.tool_index,
            tool_count=snapshot.tool_count,
        )
        self.footprint = plan.footprint()
        self.model_name = model_name(
            settings.start_flow_mm3_s,
            settings.end_flow_mm3_s,
            settings.flow_step_mm3_s,
        )
        self.extruder_slot = snapshot.filament_index + 1
        body = bind_filament_slot(body, self.extruder_slot)
        rows = tuple(
            (
                number,
                sample.nominal_flow_mm3_s,
                sample.bead.area_mm2,
                sample.bead.width_mm,
                sample.bead.height_mm,
                sample.bead.speed_mm_s,
            )
            for number, sample in enumerate((*plan.samples, *plan.omitted), 1)
        )
        required_step = (
            minimum_fitting_step(settings, workspace.bed) if plan.omitted_count else None
        )
        prefix = f"K3D_MaxFlow_{settings.start_flow_mm3_s:g}-{settings.end_flow_mm3_s:g}"
        return CalibrationOutput(
            body,
            prefix,
            ResultTable(
                ("number", "flow", "cross_section", "width", "height", "speed"),
                rows,
            ),
            omitted_count=plan.omitted_count,
            extra={
                "omitted_from": len(plan.samples),
                "required_step": required_step,
                "filament_per_sample_mm": settings.filament_per_sample_mm,
            },
        )

    @override
    def publish_job(self, output: CalibrationOutput, catalog: dict[str, str]) -> None:
        """Arm the next slice, then put the placeholder model on the plate.

        The body is written first, so the flag that the next slice is a
        calibration exists before any model appears and the user cannot slice an
        empty plate in between. Opening the model then replaces the project, and
        the existing slicing step splices the body into the exported G-code.
        """
        if not self.confirm_ready(catalog):
            return
        body_path = pending_path()
        body_path.parent.mkdir(parents=True, exist_ok=True)
        body_path.write_text(output.gcode, encoding="utf-8", newline="\n")
        footprint = self.footprint
        if footprint is None or not self.model_name:
            raise RuntimeError("The calibration footprint is unknown")
        placeholder = write_placeholder(
            orca.host.plugin.storage(),
            self.model_name,
            footprint,
            extruder_slot=self.extruder_slot,
        )
        open_in_current_orca(placeholder)
        self._report_ready(placeholder, catalog)
