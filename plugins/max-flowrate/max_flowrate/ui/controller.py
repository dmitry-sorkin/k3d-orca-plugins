"""Connect Max Flowrate planning and rendering to the Orca calculator wizard."""

import base64
import webbrowser
from collections.abc import Callable
from contextlib import suppress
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
from ...common.translations import format_message
from ...common.wizard import WizardController
from ..domain.calibration import Plan, Settings, make_plan, minimum_fitting_step
from ..gcode.model import model_name
from ..gcode.renderer import render_body
from ..parameters import FIELDS, settings_and_bed
from ..pipeline import PENDING_NAME, pending_path
from .localization import CATALOGS
from .save_dialog import open_text_file, save_png_file, save_text_file
from .session import SESSION, MaxFlowrateSession

VIEW = CalculatorView(Path(__file__).with_name("assets"), wizard=True)
"""Wizard page shipped by this calibrator instead of the shared form."""

SUPPORT_URLS = {
    "boosty": "https://boosty.to/dmitrysorkin/donate",
    "donatex": "https://donatex.gg/donate/dmitry_sorkin",
    "donate.stream": "https://donate.stream/dmitrysorkin",
}
"""Allow-listed project support pages the wizard may open."""


class MaxFlowrateController(WizardController):
    """Guide the user through the five preparation steps of the flow test."""

    methodology_url = "https://k3d.tech/calibrations/max_flowrate/"
    body_name = PENDING_NAME
    fields = FIELDS
    catalogs = CATALOGS
    guidance_field = "flow_step_mm3_s"

    def __init__(
        self,
        post_message: Callable[[dict[str, Any]], None],
        session: MaxFlowrateSession | None = None,
    ) -> None:
        super().__init__(post_message, SESSION if session is None else session)
        # The base stores the host callback as an instance attribute, which
        # shadows any method of the same name. Wrap it to log the reply types.
        self.post_message = self.logged_reply(post_message)
        self.body_gcode = ""
        """Test body without machine start and end G-code, prepared by build_output."""
        self.footprint: tuple[float, float, float, float] | None = None
        """XY box the prepared plan occupies, filled by build_output."""
        self.model_name = ""
        """Placeholder name for the prepared plan, filled by build_output."""
        self.extruder_slot = 1
        """One-based filament slot of the chosen tool, filled by build_output."""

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
            }
        )

    @override
    def on_message(self, message: Any) -> None:
        """Answer the wizard checks, then defer everything else to the base."""
        if isinstance(message, dict) and not message.get("poll"):
            self.log_action(str(message.get("type")))
        if isinstance(message, dict):
            kind = message.get("type")
            if kind in {"check_plate", "check_pipeline"}:
                self.answer_check(str(kind), message.get("check_token"))
                return
            if kind == "preparation_status":
                self.post_message({"type": "preparation", "prepared": self.preparation_ready()})
                return
            if kind == "preparation_state":
                self.report_preparation(message)
                return
            if kind == "reset_preparation":
                self.reset_preparation()
                self.post_message({"type": "preparation", "prepared": False})
                return
            handlers = {
                "save_analysis_csv": self.save_analysis_csv,
                "load_analysis_csv": self.load_analysis_csv,
                "save_analysis_image": self.save_analysis_image,
            }
            if isinstance(kind, str) and kind in handlers:
                handlers[kind](message)
                return
        super().on_message(message)

    @override
    def open_support(self, site: Any) -> None:
        """Open one of the fixed project-support pages in the system browser."""
        url = SUPPORT_URLS.get(site) if isinstance(site, str) else None
        if url is None:
            return
        with suppress(OSError, webbrowser.Error):
            if webbrowser.open_new_tab(url):
                return
        catalog = self.session.form_state.get("catalog", self.catalogs["en"])
        self.post_message(
            {
                "type": "status",
                "message": format_message(catalog, "support.unavailable", url=url),
            }
        )

    def save_analysis_csv(self, message: dict[str, Any]) -> None:
        """Ask for a save location and write the analysis CSV exported by the page."""
        try:
            path = save_text_file(
                str(message.get("filename") or "k3d_max_flowrate_analysis.csv"),
                str(message.get("content") or ""),
                str(message.get("title") or ""),
            )
        except NotImplementedError as error:
            self.post_message(
                {
                    "type": "analysis_saved",
                    "ok": False,
                    "unsupported": True,
                    "error": str(error),
                }
            )
            return
        except Exception as error:  # noqa: BLE001 - file/dialog failures must reach the page
            self.post_message(
                {
                    "type": "analysis_saved",
                    "ok": False,
                    "error": str(error) or type(error).__name__,
                }
            )
            return
        if path is None:
            self.post_message({"type": "analysis_saved", "ok": False, "cancelled": True})
            return
        self.post_message({"type": "analysis_saved", "ok": True, "path": path})

    def save_analysis_image(self, message: dict[str, Any]) -> None:
        """Ask for a save location and write the PNG exported by the analysis page."""
        try:
            content = base64.b64decode(str(message.get("content") or ""), validate=True)
            path = save_png_file(
                str(message.get("filename") or "k3d_max_flowrate_analysis.png"),
                content,
                str(message.get("title") or ""),
            )
        except NotImplementedError as error:
            self.post_message(
                {
                    "type": "analysis_image_saved",
                    "ok": False,
                    "unsupported": True,
                    "error": str(error),
                }
            )
            return
        except Exception as error:  # noqa: BLE001 - file/dialog failures must reach the page
            self.post_message(
                {
                    "type": "analysis_image_saved",
                    "ok": False,
                    "error": str(error) or type(error).__name__,
                }
            )
            return
        if path is None:
            self.post_message({"type": "analysis_image_saved", "ok": False, "cancelled": True})
            return
        self.post_message({"type": "analysis_image_saved", "ok": True, "path": path})

    def load_analysis_csv(self, message: dict[str, Any]) -> None:
        """Ask for a CSV path, read it, and send its text back to the analysis page."""
        try:
            result = open_text_file(str(message.get("title") or ""))
        except NotImplementedError as error:
            self.post_message(
                {
                    "type": "analysis_load",
                    "ok": False,
                    "unsupported": True,
                    "error": str(error),
                }
            )
            return
        except Exception as error:  # noqa: BLE001 - file/dialog failures must reach the page
            self.post_message(
                {
                    "type": "analysis_load",
                    "ok": False,
                    "error": str(error) or type(error).__name__,
                }
            )
            return
        if result is None:
            self.post_message({"type": "analysis_load", "ok": False, "cancelled": True})
            return
        self.post_message(
            {"type": "analysis_load", "ok": True, "path": result.path, "content": result.content}
        )

    @override
    def on_lifecycle_event(self, event: Any, context: Any) -> None:
        """Refresh the preparation indicator on any lifecycle change."""
        # A transient host error must not break events
        with suppress(Exception):
            self.post_message({"type": "preparation", "prepared": self.preparation_ready()})
        super().on_lifecycle_event(event, context)

    # --- calculation and publishing -----------------------------------------

    @override
    def build_output(self, values: Values, snapshot: OrcaSnapshot) -> CalibrationOutput:
        """Plan, render and tabulate the flow steps that fit the print bed."""
        inputs = settings_and_bed(values, snapshot)
        settings = inputs.settings
        bed = inputs.bed
        object_definition = inputs.klipper_object_definition
        workspace = resolve_workspace(snapshot, bed)
        plan = make_plan(settings, workspace.bed)
        # The slicer writes the machine start and end G-code, so the plugin only
        # renders the test body that replaces the sliced model motion.
        self.body_gcode = self.render_test_body(
            settings, plan, object_definition, workspace, snapshot
        )
        self.footprint = plan.footprint()
        self.model_name = model_name(
            settings.start_flow_mm3_s, settings.end_flow_mm3_s, settings.flow_step_mm3_s
        )
        self.extruder_slot = snapshot.filament_index + 1
        rows = tuple(
            (
                number,
                sample.nominal_flow_mm3_s,
                sample.bead.area_mm2,
                sample.bead.width_mm,
                sample.bead.height_mm,
                sample.bead.speed_mm_s,
            )
            for number, sample in enumerate(plan.samples, 1)
        )
        omitted_rows = tuple(
            (
                len(plan.samples) + number,
                sample.nominal_flow_mm3_s,
                sample.bead.area_mm2,
                sample.bead.width_mm,
                sample.bead.height_mm,
                sample.bead.speed_mm_s,
            )
            for number, sample in enumerate(plan.omitted, 1)
        )
        required_step = (
            minimum_fitting_step(settings, workspace.bed) if plan.omitted_count else None
        )
        prefix = f"K3D_MaxFlow_{settings.start_flow_mm3_s:g}-{settings.end_flow_mm3_s:g}"
        return CalibrationOutput(
            self.body_gcode,
            prefix,
            ResultTable(
                ("number", "flow", "cross_section", "width", "height", "speed"), rows + omitted_rows
            ),
            omitted_count=plan.omitted_count,
            extra={
                "omitted_from": len(plan.samples),
                "required_step": required_step,
                "filament_per_sample_mm": settings.filament_per_sample_mm,
            },
        )

    @staticmethod
    def render_test_body(
        settings: Settings,
        plan: Plan,
        klipper_object_definition: bool,
        workspace: Any,
        snapshot: OrcaSnapshot,
    ) -> str:
        """Render the motion that replaces the sliced model in an Orca export.

        The body selects the test tool itself, because the machine start code of
        the sliced file can leave another tool active.
        """
        return render_body(
            settings,
            plan,
            klipper_object_definition=klipper_object_definition,
            workspace=workspace,
            tool_index=snapshot.tool_index,
            tool_count=snapshot.tool_count,
        )

    @override
    def publish_job(self, output: CalibrationOutput, catalog: dict[str, str]) -> None:  # noqa: ARG002 - preserve the callback signature and keyword names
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
        with body_path.open("w", encoding="utf-8", newline="\n") as stream:
            stream.write(self.body_gcode)
        footprint = self.footprint
        if footprint is None or not self.model_name:
            raise RuntimeError("The calibration footprint is unknown")
        placeholder = write_placeholder(
            orca.host.plugin.storage(), self.model_name, footprint, extruder_slot=self.extruder_slot
        )
        open_in_current_orca(placeholder)
        self.post_message({"type": "preparation", "prepared": True})
        self.post_message(
            {
                "type": "wizard_done",
                "message": format_message(catalog, "wizard.generate.done"),
                "hint": format_message(catalog, "wizard.generate.hint"),
                "path": str(placeholder),
            }
        )
