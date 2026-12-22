"""Connect Max Flowrate planning and rendering to the Orca calculator wizard."""

from collections.abc import Callable
from pathlib import Path
from typing import Any
import base64
import webbrowser

import orca

from ...common.assets import CalculatorView
from ...common.calibrator import CalibrationController, CalibrationOutput, ResultTable
from ...common.errors import CalibrationError
from ...common.orca_workspace import resolve_workspace
from ...common.preview import open_in_current_orca
from ...common.profiles import OrcaSnapshot
from ...common.translations import format_message
from ..domain.calibration import Plan, Settings, make_plan, minimum_fitting_step
from ...common.placeholder import write_placeholder
from ..gcode.model import model_name
from ..gcode.renderer import render_body
from ..parameters import FIELDS, settings_and_bed
from ..pipeline import pending_path
from .localization import CATALOGS
from .save_dialog import open_text_file, save_png_file, save_text_file
from .session import SESSION, MaxFlowrateSession

VIEW = CalculatorView(Path(__file__).with_name("assets"))
"""Wizard page shipped by this calibrator instead of the shared form."""

PIPELINE_KEY = "slicing_pipeline_plugin"
"""Print setting that lists the slicing-pipeline capabilities to run."""

CAPABILITY_NAME = "K3D Kalibrators"
"""The name this plugin registers for its post-processing step."""

LEGACY_NAMES = (CAPABILITY_NAME, "K3D Calibrators", "K3D Max Flowrate")
"""Names accepted in the pipeline setting: the current one and the old one."""

SUPPORT_URLS = {
    "boosty": "https://boosty.to/dmitrysorkin/donate",
    "donatex": "https://donatex.gg/donate/dmitry_sorkin",
    "donate.stream": "https://donate.stream/dmitrysorkin",
}
"""Allow-listed project support pages the wizard may open."""


class MaxFlowrateController(CalibrationController):
    """Guide the user through the five preparation steps of the flow test."""

    methodology_url = "https://k3d.tech/calibrations/max_flowrate/"
    fields = FIELDS
    catalogs = CATALOGS
    guidance_field = "flow_step_mm3_s"

    def __init__(self, post_message: Callable[[dict[str, Any]], None],
                 session: MaxFlowrateSession | None = None) -> None:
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
    def get_ui() -> str:
        """Assemble the wizard page from this calibrator's packaged assets."""
        return VIEW.document()

    # --- preparation checks -------------------------------------------------

    @staticmethod
    def pipeline_ready() -> bool:
        """Tell whether this plugin's step is selected in the slicing pipeline.

        The setting can only be edited from a Script worker, so the page may
        check it but never change it.
        """
        raw = orca.host.preset_bundle().full_config_value(PIPELINE_KEY)
        # Orca stores a text list: either a Python list of entries or one string
        # with separators. A saved preset may also keep the manifest form
        # "wheel;;Capability name", so compare the part after the last ";".
        if isinstance(raw, str):
            text = raw.strip()
            entries = None
            if text.startswith("[") and text.endswith("]"):
                try:
                    import json
                    parsed = json.loads(text)
                    if isinstance(parsed, list):
                        entries = [str(item) for item in parsed]
                except Exception:  # noqa: BLE001 - fall back to the separator split
                    entries = None
            if entries is None:
                entries = [part for part in text.replace(",", ";").split(";") if part.strip()]
        elif isinstance(raw, (list, tuple)):
            entries = [str(item) for item in raw]
        else:
            entries = [] if raw is None else [str(raw)]
        Path(orca.host.plugin.storage()).mkdir(parents=True, exist_ok=True)
        try:
            with (Path(orca.host.plugin.storage()) / "pipeline_probe.txt").open("w", encoding="utf-8") as stream:
                stream.write(f"raw={raw!r}\nentries={entries!r}\n")
        except OSError:
            pass
        wanted = {name.casefold() for name in LEGACY_NAMES}
        # A saved setting may also carry a manifest entry or a plugin id, so a
        # bare mention of either name counts as selected.
        mentions = ("k3d calibrators", "k3d kalibrators", "max flowrate")
        if isinstance(raw, str) and any(hint in raw.casefold() for hint in mentions):
            return True
        for entry in entries:
            cleaned = str(entry).strip().strip('"').strip("'").strip()
            name = cleaned.split(";;")[-1].strip().strip('"').strip("'").strip().casefold()
            if name in wanted or any(hint in name for hint in mentions):
                return True
        return False

    @staticmethod
    def plate_has_only_placeholder() -> bool:
        """Tell whether the project contains only our own calibration frame."""
        try:
            objects = orca.host.model().objects()
        except Exception:  # noqa: BLE001 - the host may be between projects
            return False
        return bool(objects) and all(
            str(getattr(item, "name", "")).startswith("k3d_max_flowrate_") for item in objects
        )

    @staticmethod
    def plate_is_empty() -> bool:
        """Tell whether the project has no model that would be replaced."""
        return not orca.host.model().objects()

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
                self.post_message({
                    "type": "preparation_state",
                    "prepared": self.preparation_ready(),
                    "plate": empty,
                    "plate_own_only": own_only,
                    "pipeline": ready,
                    "poll": bool(message.get("poll")),
                })
                return
            if kind == "reset_preparation":
                self.reset_preparation()
                self.post_message({"type": "preparation", "prepared": False})
                return
            if kind == "save_analysis_csv":
                self.save_analysis_csv(message)
                return
            if kind == "load_analysis_csv":
                self.load_analysis_csv(message)
                return
            if kind == "save_analysis_image":
                self.save_analysis_image(message)
                return
            if kind == "open_support":
                self.open_support(message.get("site"))
                return
        super().on_message(message)

    @staticmethod
    def localized_error(error: CalibrationError, catalog: dict[str, str]) -> dict[str, Any]:
        """Use short field-prefixed messages for numeric wizard input errors."""
        if error.key == "error.range":
            field = catalog.get(f"field.{error.field}", error.field or "")
            if error.values.get("format"):
                message = format_message(catalog, "error.field_format", field=field)
            else:
                message = format_message(catalog, "error.field_range", field=field,
                                         minimum=error.values.get("minimum", ""),
                                         maximum=error.values.get("maximum", ""))
            return {"field": error.field, "message": message}
        return CalibrationController.localized_error(error, catalog)

    def open_support(self, site: object) -> None:
        """Open one of the fixed project-support pages in the system browser."""
        url = SUPPORT_URLS.get(site) if isinstance(site, str) else None
        if url is None:
            return
        try:
            if webbrowser.open_new_tab(url):
                return
        except (OSError, webbrowser.Error):
            pass
        catalog = self.session.form_state.get("catalog", self.catalogs["en"])
        self.post_message({
            "type": "status",
            "message": format_message(catalog, "support.unavailable", url=url),
        })

    def save_analysis_csv(self, message: dict[str, Any]) -> None:
        """Ask for a save location and write the analysis CSV exported by the page."""
        try:
            path = save_text_file(
                str(message.get("filename") or "k3d_max_flowrate_analysis.csv"),
                str(message.get("content") or ""),
                str(message.get("title") or ""),
            )
        except NotImplementedError as error:
            self.post_message({
                "type": "analysis_saved", "ok": False, "unsupported": True, "error": str(error),
            })
            return
        except Exception as error:  # noqa: BLE001 - file/dialog failures must reach the page
            self.post_message({
                "type": "analysis_saved", "ok": False, "error": str(error) or type(error).__name__,
            })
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
            self.post_message({
                "type": "analysis_image_saved", "ok": False, "unsupported": True, "error": str(error),
            })
            return
        except Exception as error:  # noqa: BLE001 - file/dialog failures must reach the page
            self.post_message({
                "type": "analysis_image_saved", "ok": False, "error": str(error) or type(error).__name__,
            })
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
            self.post_message({
                "type": "analysis_load", "ok": False, "unsupported": True, "error": str(error),
            })
            return
        except Exception as error:  # noqa: BLE001 - file/dialog failures must reach the page
            self.post_message({
                "type": "analysis_load", "ok": False, "error": str(error) or type(error).__name__,
            })
            return
        if result is None:
            self.post_message({"type": "analysis_load", "ok": False, "cancelled": True})
            return
        path, content = result
        self.post_message({"type": "analysis_load", "ok": True, "path": path, "content": content})

    def on_lifecycle_event(self, event: object, context: object) -> None:
        """Refresh the preparation indicator on any lifecycle change."""
        try:
            self.post_message({"type": "preparation", "prepared": self.preparation_ready()})
        except Exception:  # noqa: BLE001 - a transient host error must not break events
            pass
        super().on_lifecycle_event(event, context)

    @staticmethod
    def prepared_bodies() -> list[Path]:
        """List prepared flow bodies in this and earlier plugin storage folders."""
        own = pending_path()
        folder = own.parent
        try:
            found = {path for path in folder.parent.glob(f"*/{own.name}") if path.is_file()}
        except OSError:
            found = set()
        if own.is_file():
            found.add(own)
        return sorted(found)

    @classmethod
    def preparation_ready(cls) -> bool:
        """Tell whether a calibration body is waiting for the next slice."""
        return bool(cls.prepared_bodies())

    @classmethod
    def reset_preparation(cls) -> None:
        """Disarm the next slice by removing every prepared flow body."""
        for path in cls.prepared_bodies():
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

    def logged_reply(self, post: Callable[[dict[str, Any]], None]) -> Callable[[dict[str, Any]], None]:
        """Return a callback that logs the reply type and then sends it."""
        def send(message: dict[str, Any]) -> None:
            try:
                if isinstance(message, dict) and message.get("poll"):
                    post(message)
                    return
                kind = message.get("type") if isinstance(message, dict) else type(message).__name__
                detail = ""
                if isinstance(message, dict) and message.get("type") == "errors":
                    detail = " " + "; ".join(str(item.get("message")) for item in message.get("items", []))
                elif isinstance(message, dict) and message.get("type") == "status":
                    detail = " " + str(message.get("message"))
                self.log_action(f"-> {kind}{detail}")
            except Exception:  # noqa: BLE001 - diagnostics must never break a reply
                pass
            post(message)

        return send

    @staticmethod
    def log_action(action: str) -> None:
        """Append one line per incoming wizard action, for diagnosing silence."""
        try:
            directory = Path(orca.host.plugin.storage())
            directory.mkdir(parents=True, exist_ok=True)
            with (directory / "wizard_log.txt").open("a", encoding="utf-8") as stream:
                stream.write(f"{action}\n")
        except Exception:  # noqa: BLE001 - logging must never break the page
            return

    def answer_check(self, action: str, token: object = None) -> None:
        """Report one preparation check with its error text and a hint."""
        catalog = self.session.form_state.get("catalog", self.catalogs["en"])
        extra = {"check_token": token} if token is not None else {}
        if action == "check_plate":
            try:
                empty = self.plate_is_empty()
                own_only = self.plate_has_only_placeholder()
            except Exception as error:  # noqa: BLE001 - the host may be between projects
                self.post_message({"type": "wizard_check", "step": "plate", "ok": False,
                                   "message": format_message(catalog, "wizard.plate.error"),
                                   "hint": str(error) or type(error).__name__, **extra})
                return
            self.post_message({
                "type": "wizard_check", "step": "plate", "ok": empty,
                "plate_own_only": own_only,
                "message": format_message(catalog, "wizard.plate.ok" if empty else "wizard.plate.error"),
                "hint": "" if empty else format_message(catalog, "wizard.plate.hint"),
                **extra,
            })
            return
        try:
            ready = self.pipeline_ready()
        except Exception as error:  # noqa: BLE001 - presets may still be loading
            self.post_message({"type": "wizard_check", "step": "pipeline", "ok": False,
                               "message": format_message(catalog, "wizard.pipeline.error"),
                               "hint": str(error) or type(error).__name__, **extra})
            return
        self.post_message({
            "type": "wizard_check", "step": "pipeline", "ok": ready,
            "message": format_message(catalog, "wizard.pipeline.ok" if ready else "wizard.pipeline.error"),
            "hint": "" if ready else format_message(catalog, "wizard.pipeline.hint"),
            **extra,
        })

    # --- calculation and publishing -----------------------------------------

    def build_output(self, values: dict[str, object], snapshot: OrcaSnapshot) -> CalibrationOutput:
        """Plan, render and tabulate the flow steps that fit the print bed."""
        settings, bed, object_definition = settings_and_bed(values, snapshot)
        workspace = resolve_workspace(snapshot, bed)
        plan = make_plan(settings, workspace.bed)
        # The slicer writes the machine start and end G-code, so the plugin only
        # renders the test body that replaces the sliced model motion.
        self.body_gcode = self.render_test_body(settings, plan, object_definition, workspace, snapshot)
        self.footprint = plan.footprint()
        self.model_name = model_name(settings.start_flow_mm3_s, settings.end_flow_mm3_s,
                                     settings.flow_step_mm3_s)
        self.extruder_slot = snapshot.filament_index + 1
        rows = tuple(
            (number, sample.nominal_flow_mm3_s, sample.bead.area_mm2,
             sample.bead.width_mm, sample.bead.height_mm, sample.bead.speed_mm_s)
            for number, sample in enumerate(plan.samples, 1)
        )
        omitted_rows = tuple(
            (len(plan.samples) + number, sample.nominal_flow_mm3_s, sample.bead.area_mm2,
             sample.bead.width_mm, sample.bead.height_mm, sample.bead.speed_mm_s)
            for number, sample in enumerate(plan.omitted, 1)
        )
        required_step = minimum_fitting_step(settings, workspace.bed) if plan.omitted_count else None
        prefix = f"K3D_MaxFlow_{settings.start_flow_mm3_s:g}-{settings.end_flow_mm3_s:g}"
        return CalibrationOutput(
            self.body_gcode, prefix,
            ResultTable(("number", "flow", "cross_section", "width", "height", "speed"),
                        rows + omitted_rows),
            omitted_count=plan.omitted_count,
            extra={"omitted_from": len(plan.samples), "required_step": required_step,
                   "filament_per_sample_mm": settings.filament_per_sample_mm},
        )

    @staticmethod
    def render_test_body(settings: Settings, plan: Plan, klipper_object_definition: bool,
                         workspace: Any, snapshot: OrcaSnapshot) -> str:
        """Render the motion that replaces the sliced model in an Orca export.

        The body selects the test tool itself, because the machine start code of
        the sliced file can leave another tool active.
        """
        return render_body(settings, plan, klipper_object_definition=klipper_object_definition,
                           workspace=workspace, tool_index=snapshot.tool_index,
                           tool_count=snapshot.tool_count)

    def confirm_ready(self, catalog: dict[str, str]) -> bool:
        """Re-check the plate and the pipeline right before publishing.

        The wizard checks both while the user walks through it, but the project
        or the print setting can change afterwards, so generation verifies them
        again and reports the failing block instead of arming a job.
        """
        try:
            empty = self.plate_is_empty()
        except Exception:  # noqa: BLE001 - the host may be between projects
            empty = False
        if not empty:
            self.post_message({
                "type": "wizard_check", "step": "plate", "ok": False,
                "message": format_message(catalog, "wizard.plate.occupied"),
                "hint": format_message(catalog, "wizard.plate.hint"),
            })
            return False
        try:
            ready = self.pipeline_ready()
        except Exception:  # noqa: BLE001 - presets may still be loading
            ready = False
        if not ready:
            self.post_message({
                "type": "wizard_check", "step": "pipeline", "ok": False,
                "message": format_message(catalog, "wizard.pipeline.changed"),
                "hint": format_message(catalog, "wizard.pipeline.hint"),
            })
            return False
        return True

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
        with body_path.open("w", encoding="utf-8", newline="\n") as stream:
            stream.write(self.body_gcode)
        footprint = self.footprint
        if footprint is None or not self.model_name:
            raise RuntimeError("The calibration footprint is unknown")
        placeholder = write_placeholder(orca.host.plugin.storage(), self.model_name, footprint,
                                        extruder_slot=self.extruder_slot)
        open_in_current_orca(placeholder)
        self.post_message({"type": "preparation", "prepared": True})
        self.post_message({
            "type": "wizard_done",
            "message": format_message(catalog, "wizard.generate.done"),
            "hint": format_message(catalog, "wizard.generate.hint"),
            "path": str(placeholder),
        })
