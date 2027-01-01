"""Run the dimensional accuracy workflow inside Orca's Pages callbacks."""

import webbrowser
from base64 import b64encode
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from shutil import copyfile
from typing import Any
from uuid import uuid4

import orca

from ...common.assets import CalculatorView
from ...common.errors import CalibrationError
from ...common.live_profiles import current_profiles
from ...common.locale import host_locale, load_catalogs
from ...common.preferences import (
    TranslationPreferences,
    notify_language_changed,
    register_language_listener,
)
from ...common.preview import open_in_current_orca
from ...common.profiles import read_snapshot
from ...common.translations import format_message, language_choices, messages
from ..calculation import DIMENSIONS, Correction, calculate, measurements
from ..integration.project import Project, metadata, receipt_entry_id, same_scale
from ..integration.storage import AccuracyStorage, saved_correction

ASSETS = Path(__file__).with_name("assets")
VIEW = CalculatorView(ASSETS)
CATALOGS = load_catalogs(Path(__file__).with_name("i18n"))
METHOD = "https://k3d.tech/calibrations/accuracy/"
TEST_MODEL = "k3d_accuracy_test_v8.stl"
DIMENSION_GUIDE = {
    name: "data:image/png;base64," + b64encode((ASSETS / filename).read_bytes()).decode("ascii")
    for name, filename in (("seam", "seam.png"), ("diagram", "measurements.png"))
}


def profile(filament_index: int = 0) -> dict[str, Any]:
    """Copy identifiers and effective tool choice from the active Orca presets."""
    snapshot = read_snapshot(current_profiles(), filament_index=filament_index)
    return {
        "printer": snapshot.printer_name,
        "process": snapshot.process_name,
        "filament": snapshot.filament_names[snapshot.filament_index],
        "plate": snapshot.plate_name,
        "nozzle": snapshot.tool_diameters[snapshot.tool_index],
        "tool": snapshot.tool_index + 1,
    }


def same_material(first: dict[str, Any], second: dict[str, Any]) -> bool:
    """Match confirmed corrections by printer preset, material, nozzle and tool."""
    return all(first[key] == second[key] for key in ("printer", "filament", "nozzle", "tool"))


def project_path() -> str:
    """Read the current project path when the installed build exposes it."""
    getter = getattr(orca.host.plater(), "project_path", None)
    return getter() if getter else ""


def active_plate() -> int:
    """Return zero-based active plate, using plate one on older single-plate hosts."""
    getter = getattr(orca.host.model(), "current_plate_index", None)
    return max(0, getter()) if getter else 0


def export_project(path: Path) -> Project:
    """Ask Orca to save a new project copy, including unsaved overrides."""
    exporter = getattr(orca.host.plater(), "export_3mf_copy", None)
    if not callable(exporter):
        raise CalibrationError("error.export_api")
    exporter(str(path))
    return Project(path)


@dataclass(frozen=True)
class TestModel:
    object_id: str
    filament_slot: int


def printable_test(project: Project, plate: int) -> TestModel:
    """Return the K3D test object's ID and slot for an unscaled baseline."""
    if len(project.instances) != 1 or len(project.plates.get(plate, ())) != 1:
        raise CalibrationError("error.test_model")
    (item,) = project.instances.values()
    obj = project.objects[item.object_id]
    name = metadata(obj).get("name", "")
    sources = [metadata(part).get("source_file", "") for part in obj.findall("part")]
    if not any(
        Path(value).name.lower().removesuffix(".stl") == TEST_MODEL.removesuffix(".stl")
        for value in [
            name,
            *sources,
        ]
    ):
        raise CalibrationError("error.test_model")
    # Rotating the test relabels its asymmetrical measuring arms. Require
    # the original orientation and nominal scale, but allow any XY position.
    if not item.printable or not same_scale(item.transform[:9], (1, 0, 0, 0, 1, 0, 0, 0, 1)):
        raise CalibrationError("error.test_orientation")
    slot = project.filament_slot(obj)
    if slot is None:
        raise CalibrationError("error.test_model")
    return TestModel(item.object_id, slot)


@dataclass(frozen=True)
class ProjectRevision:
    run_id: str
    correction: Correction
    plate: int
    path: str
    digest: str


class AccuracyController:
    """Coordinate a view with saved runs and private, reversible 3MF files.

    A browser never provides a filesystem path or an arbitrary launch target.
    Rebuild a project plan from a fresh snapshot at confirmation time so
    corrections cannot silently target models changed since the preview.
    """

    def __init__(self, send: Callable[[dict[str, Any]], None]) -> None:
        self.send = send
        self.pending: ProjectRevision | None = None
        self.catalog = CATALOGS["en"]
        self.webview_locale: str | None = None
        register_language_listener(self)

    def get_ui(self) -> str:
        """Render the reusable form for the dedicated Orca page."""
        return VIEW.document()

    def _run_action(self, storage: AccuracyStorage, action: str, message: dict[str, Any]) -> None:
        run = storage.run(message.get("id", ""))
        if action == "load":
            self.publish_run(run)
        elif action == "delete":
            self.delete_run(storage, run)
        elif action == "calculate":
            self.calculate_run(storage, run, message)
        elif action == "verification":
            self.verification(storage, run)
        elif action == "confirm":
            self.confirm_run(storage, run, message)
        else:
            self.apply_to_project(storage, run, action == "apply")

    def _add_model(self, storage: AccuracyStorage) -> None:
        if orca.host.model().objects():
            message_text = self.catalog["error.occupied"]
            orca.host.ui.message(message_text, title=self.catalog["title"], icon="warning")
            return
        path = storage.root / TEST_MODEL
        if not path.is_file():
            copyfile(ASSETS / TEST_MODEL, path)
        self.open_file(path)

    def _dispatch(self, storage: AccuracyStorage, action: str, message: dict[str, Any]) -> None:
        if action in {"ready", "refresh", "language", "translation", "clear_translations"}:
            self.state(storage, action, message)
        elif action == "help":
            if not webbrowser.open_new_tab(METHOD):
                self.send({"type": "file", "path": METHOD, "message": self.catalog["method"]})
        elif action == "add_model":
            self._add_model(storage)
        elif action == "capture":
            self.capture(storage)
        elif action == "new":
            self.pending = None
            self.send(
                {
                    "type": "reset",
                    "history": self.history(storage),
                    "message": self.catalog["new_run_status"],
                },
            )
        elif action in {"load", "delete", "calculate", "verification", "confirm", "plan", "apply"}:
            self._run_action(storage, action, message)

    def on_message(self, message: Any) -> None:
        """Dispatch UI actions using the current plugin callback's storage."""
        if not isinstance(message, dict) or not isinstance(message.get("type"), str):
            return
        if isinstance(message.get("webview_locale"), str):
            self.webview_locale = message["webview_locale"]
        try:
            storage = AccuracyStorage(orca.host.plugin.storage())
            action = message["type"]
            self._dispatch(storage, action, message)
        except CalibrationError as error:
            self.send(
                {
                    "type": "error",
                    "message": format_message(self.catalog, error.key, **error.values),
                },
            )
        except Exception as error:  # noqa: BLE001 - isolate native host failures at the WebView boundary
            self.send(
                {
                    "type": "error",
                    "message": format_message(self.catalog, "error.runtime", detail=str(error)),
                },
            )

    def state(self, storage: AccuracyStorage, action: str, payload: dict[str, Any]) -> None:
        """Load locale and project context without resetting an active draft."""
        preferences = TranslationPreferences(orca.host.plugin.storage())
        saved = preferences.read()
        preferences.apply_action(saved, action, payload, CATALOGS)
        auto = host_locale(orca.host, payload.get("webview_locale")).language
        self.catalog = messages(CATALOGS, auto, saved["language"], saved["custom"])
        if action in {"language", "translation", "clear_translations"}:
            notify_language_changed(self)
        self.send(
            {
                "type": "state",
                "strings": self.catalog,
                "language": saved["language"],
                "languages": language_choices(saved["custom"]),
                "history": self.history(storage),
                "profile": profile(),
                "dimensions": [asdict(item) for item in DIMENSIONS],
                "has_translations": bool(saved["custom"]),
                "methodology_url": METHOD,
                **({"images": DIMENSION_GUIDE} if action == "ready" else {}),
            },
        )

    def refresh_language(self) -> None:
        """Re-render this open page after another calibrator changed the language."""
        storage = AccuracyStorage(orca.host.plugin.storage())
        self.state(storage, "refresh", {"webview_locale": self.webview_locale})

    @staticmethod
    def history(storage: AccuracyStorage) -> list[dict[str, Any]]:
        """List resumable baselines and confirmed calibration runs."""
        return [
            {
                "id": run["id"],
                "created": run["created"],
                "profile": run["profile"],
                "verified": run["verified"],
                "calculated": run["correction"] is not None,
            }
            for run in storage.runs()
        ]

    def publish_run(self, run: dict[str, Any], storage: AccuracyStorage | None = None) -> None:
        """Send the selected run and a notes entry once a correction exists."""
        note = ""
        correction = None
        correction_error = None
        if run["correction"]:
            try:
                correction = saved_correction(run)
            except CalibrationError as error:
                correction_error = format_message(self.catalog, error.key, **error.values)
                # Keep the measurements editable even if this older result
                # cannot be applied or used to verify the calibration.
                run = run | {
                    "correction": None,
                    "predicted": {},
                    "verification": None,
                    "verified": False,
                }
        if correction:
            context = run["profile"]
            note = format_message(
                self.catalog,
                "notes.line",
                date=run["created"][:10],
                printer=context["printer"],
                filament=context["filament"],
                nozzle=context["nozzle"],
                x=f"{correction.scale_x:.2%}",
                y=f"{correction.scale_y:.2%}",
                contour=f"{correction.contour_mm:+.3f}",
            )
        self.send(
            {
                "type": "run",
                "run": run,
                "note": note,
                "orca_correction": asdict(correction) if correction else None,
                "correction_error": correction_error,
                **({"history": self.history(storage)} if storage is not None else {}),
            },
        )

    def delete_run(self, storage: AccuracyStorage, run: dict[str, Any]) -> None:
        """Confirm removal of this run's history entry before deleting it."""
        answer = orca.host.ui.message(
            self.catalog["delete_prompt"],
            title=self.catalog["delete_run"],
            buttons="yes_no",
            icon="question",
        )
        if answer != "yes":
            return
        storage.delete_run(run["id"])
        self.pending = None
        self.send(
            {
                "type": "reset",
                "history": self.history(storage),
                "message": self.catalog["deleted_status"],
            },
        )

    def open_file(self, path: Path) -> None:
        """Queue an STL or 3MF and give a manual path regardless of delivery.

        Orca may ask how to open a 3MF, or whether to save the current project.
        A successful native message only means the request was queued.
        """
        key = "file.project" if path.suffix == ".3mf" else "file.model"
        try:
            open_in_current_orca(path)
        except (OSError, RuntimeError):
            key += ".manual"
        self.send({"type": "file", "path": str(path), "message": self.catalog[key]})

    def capture(self, storage: AccuracyStorage) -> None:
        """Snapshot the only test model and its original printing settings."""
        if len(orca.host.model().objects()) != 1:
            raise CalibrationError("error.test_model")
        key = uuid4().hex
        baseline = storage.path(key, ".baseline.3mf")
        try:
            project = export_project(baseline)
            plate = active_plate()
            model = printable_test(project, plate)
            context = profile(model.filament_slot - 1)
            if not context["nozzle"] or not context["filament"]:
                raise CalibrationError("error.profile")
            run: dict[str, Any] = {
                "id": key,
                "created": datetime.now(timezone.utc).isoformat(),
                "profile": context,
                "plate_index": plate,
                "baseline_contour": project.contour(model.object_id),
                "verified": False,
                "applied": False,
                "goal": "absolute",
                "use_contour": True,
                "before": {},
                "after": {},
                "predicted": {},
                "correction": None,
                "verification": None,
            }
            storage.save_run(run)
        except Exception:
            baseline.unlink(missing_ok=True)
            raise
        self.publish_run(run, storage)

    def calculate_run(
        self,
        storage: AccuracyStorage,
        run: dict[str, Any],
        payload: dict[str, Any],
    ) -> None:
        """Calculate workbook results and invalidate any earlier verification.

        Orca's contour setting is absolute. In the zero-contour mode, fit
        scale while removing the existing contour from the predicted result.
        """
        before = self.parse_measurements(payload)
        goal, use_contour = payload.get("goal", ""), payload.get("use_contour") is True
        baseline = run["baseline_contour"]
        calculation = calculate(before, goal, use_contour, baseline)
        correction = calculation.correction
        predicted = calculation.predicted
        if (before, goal, use_contour, asdict(correction)) != (
            run["before"],
            run["goal"],
            run["use_contour"],
            run["correction"],
        ):
            run.update(after={}, verified=False, verification=None, applied=False)
        run.update(
            before=before,
            goal=goal,
            use_contour=use_contour,
            predicted=predicted,
            correction=asdict(correction),
            contour_delta=correction.contour_mm - baseline,
        )
        storage.save_run(run)
        self.publish_run(run, storage)

    @staticmethod
    def parse_measurements(payload: dict[str, Any]) -> dict[str, Any]:
        """Convert the form's ten values and return a localized field error."""
        try:
            values = payload.get("values")
            return measurements(values if isinstance(values, dict) else {})
        except ValueError as error:
            raise CalibrationError("error.measurement", dimension=str(error)) from error

    def verification(self, storage: AccuracyStorage, run: dict[str, Any]) -> None:
        """Open a correctly scaled copy of the original calibration setup."""
        correction = saved_correction(run)
        if run["verification"]:
            path = storage.path(run["verification"], ".verification.3mf")
            if path.is_file():
                self.open_file(path)
                return
        project = Project(storage.path(run["id"], ".baseline.3mf"))
        slot = printable_test(project, run["plate_index"]).filament_slot
        plan = project.plan(
            run["plate_index"],
            {slot},
            correction,
            tool_index=run["profile"].get("tool", 1) - 1,
        )
        changes = plan.changes
        skipped = plan.skipped
        if not changes or skipped:
            if skipped and skipped[0]["reason"] in {"workspace", "geometry"}:
                raise CalibrationError(f"error.verification_{skipped[0]['reason']}")
            raise CalibrationError("error.test_model")
        key = uuid4().hex
        path = storage.path(key, ".verification.3mf")
        project.write(path, changes)
        run["verification"] = key
        storage.save_run(run)
        self.publish_run(run)
        self.open_file(path)

    def confirm_run(
        self,
        storage: AccuracyStorage,
        run: dict[str, Any],
        payload: dict[str, Any],
    ) -> None:
        """Save all measurements from the second print and confirm the run."""
        if not run["verification"]:
            raise CalibrationError("error.verification")
        saved_correction(run)
        run.update(after=self.parse_measurements(payload), verified=True)
        storage.save_run(run)
        self.publish_run(run, storage)

    def apply_to_project(
        self,
        storage: AccuracyStorage,
        run: dict[str, Any],
        confirmed: bool,
    ) -> None:
        """Preview or create a corrected copy of the current plate.

        Only slots matching the calibration's printer, filament and nozzle
        are eligible. A separate verification print is optional.
        Compare a second export with the reviewed plan before writing. Retain
        all other plates and project-wide presets in the copy.
        """
        correction = saved_correction(run)
        plate = active_plate()
        project_file = project_path()
        slots = {
            index + 1
            for index, _ in enumerate(orca.host.preset_bundle().current_filament_preset_names())
            if same_material(run["profile"], profile(index))
        }
        if not slots:
            raise CalibrationError("error.profile_match")
        key = uuid4().hex
        source = storage.path(key, ".review.3mf")
        try:
            project = export_project(source)
            receipt = storage.receipt(project_file, project.receipt_id)
            if project.receipt_id is not None and receipt is None:
                raise CalibrationError("error.receipt_missing")
            plan = project.plan(
                plate,
                slots,
                correction,
                receipt,
                tool_index=run["profile"].get("tool", 1) - 1,
            )
            rows = plan.changes
            skipped = plan.skipped
            revision = ProjectRevision(
                run["id"],
                correction,
                plate,
                project_file,
                project.revision(),
            )
            changed = [
                row
                for row in rows
                if not same_scale(row["current_scale"], row["scale"])
                or abs(row["contour"] - row["current_contour"]) > 1e-7
            ]
            if not confirmed or revision != self.pending or not changed:
                self.pending = revision
                self.send(
                    {
                        "type": "plan",
                        "rows": changed,
                        "skipped": skipped,
                        "unchanged": len(rows) - len(changed),
                        "stale": confirmed and bool(changed),
                    },
                )
                return
            target = storage.root / f"K3D-Accuracy-Applied-{key}.3mf"
            project.write(target, changed, receipt_id=key)
            # Preserve the receipts for corrections on earlier plates as well.
            replaced = {row["previous_key"] for row in rows}
            existing = [
                row
                for row in (receipt or {}).get("entries", [])
                if receipt_entry_id(row) not in replaced
            ]
            updated = [
                {
                    **{field: value for field, value in row.items() if field != "previous_key"},
                    "id": uuid4().hex,
                }
                for row in rows
            ]
            storage.write(
                storage.path(key, ".receipt.json"),
                {"path": str(target), "entries": existing + updated},
            )
            if not run.get("applied"):
                run["applied"] = True
                storage.save_run(run)
        finally:
            source.unlink(missing_ok=True)
        self.pending = None
        self.send({"type": "done"})
        self.open_file(target)
