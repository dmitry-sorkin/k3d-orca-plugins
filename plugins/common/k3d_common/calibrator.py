"""Shared Orca Pages protocol for calibrators with a profile, form and G-code job."""

import json
import webbrowser
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from typing import Any

import orca

from .assets import CALIBRATION_VIEW
from .errors import CalibrationError
from .forms import Field, Values, field_schema, resolve_fields
from .jobs import save_job
from .live_profiles import current_profiles, forget_current_plate_map
from .locale import HostLocale, host_locale, normalize_locale
from .preferences import (
    TranslationPreferences,
    TranslationState,
    notify_language_changed,
    register_language_listener,
)
from .preview import open_in_current_preview
from .profiles import OrcaSnapshot, filament_count, read_snapshot
from .session import CalibrationSession
from .translations import format_message, language_choices, messages


@dataclass(frozen=True)
class ResultTable:
    """One localized table and its numerical or localized-label cells."""

    columns: tuple[str, ...]
    rows: tuple[tuple[float | str, ...], ...]


@dataclass(frozen=True)
class CalibrationNote:
    """Informational result text with its interpolation values."""

    key: str
    values: dict[str, Any]
    blocking: bool = True
    """Whether this warning requires explicit confirmation before preparation."""


@dataclass(frozen=True)
class CalibrationOutput:
    """G-code and the tables used to inspect its exact test values before export."""

    gcode: str
    filename_prefix: str
    samples: ResultTable
    secondary: ResultTable | None = None
    omitted_count: int = 0
    notes: tuple[CalibrationNote, ...] = ()
    warnings: tuple[CalibrationNote, ...] = ()
    extra: dict[str, Any] = field(default_factory=dict)
    """Additional JSON fields for the samples message, e.g. omitted rows info."""


_lifecycle_events = getattr(orca, "LifecycleEvent", None)
SETTINGS_EVENTS = tuple(
    event
    for name in (
        "PresetSelected",
        "PresetSaved",
        "PlateSelected",
        "ProjectOpened",
        "NewProject",
        "ProjectClosed",
        "ProjectDirtyChanged",
    )
    if (event := getattr(_lifecycle_events, name, None)) is not None
)
"""Available Orca lifecycle events that can change a profile or the plate."""

PLATE_MAP_EVENTS = SETTINGS_EVENTS + tuple(
    event
    for name in ("SliceStarted", "GCodeExportFinished", "SlicingJobComplete")
    if (event := getattr(_lifecycle_events, name, None)) is not None
)
"""Lifecycle events that can change the filament-to-extruder assignment."""

KEEP_CONFIRMED_SETTINGS = {"resume", "language", "translation", "clear_translations"}
"""Actions that keep the last confirmed snapshot when the Orca profile changes."""

SUPPORT_URLS = {
    "boosty": "https://boosty.to/dmitrysorkin/donate",
    "donatex": "https://donatex.gg/donate/dmitry_sorkin",
    "donate.stream": "https://donate.stream/dmitrysorkin",
}
"""Allow-listed project support pages the pages may open."""


class CalibrationController:
    """Adapt one browser view to the shared session, profiles and job renderer.

    The controller can reply through either a native tab or the catalog
    bridge. Host operations execute inside the Orca Pages callback that
    received the message.
    """

    fields: tuple[Field, ...]
    catalogs: dict[str, dict[str, str]]
    preferences_filename = "language.json"
    guidance_field: str | None = None
    methodology_url: str | None = None
    refresh_filament_count = False
    """Whether page and first-step rechecks compare the live filament count."""

    def __init__(
        self,
        post_message: Callable[[dict[str, Any]], None],
        session: CalibrationSession,
    ) -> None:
        self.post_message = post_message
        self.session = session
        self.webview_locale: str | None = None
        register_language_listener(self)

    def disconnect(self) -> None:
        """Detach this view from shared notifications and retain the session draft."""
        self.session.views.discard(self)

    @staticmethod
    def get_ui() -> str:
        """Assemble the UI from the packaged shared calculator view."""
        return CALIBRATION_VIEW.document()

    def on_lifecycle_event(self, event: Any, context: Any) -> None:  # noqa: ARG002 - preserve the callback signature and keyword names
        """Ask the browser to recheck after the host finishes applying a change."""
        # The event can arrive before Orca finishes applying the preset. Let
        # the WebView request a fresh snapshot on a later turn of the UI loop.
        if event in PLATE_MAP_EVENTS:
            forget_current_plate_map()
        if event in SETTINGS_EVENTS:
            self.post_message({"type": "settings_event"})

    def current_snapshot(self) -> OrcaSnapshot:
        """Read the filament chosen on the page and its mapped tool.

        The chosen filament drives material vectors, while filament_map
        selects the tool for nozzle diameter, travel speed, acceleration,
        printable height, retraction and machine limits.
        """
        return read_snapshot(
            current_profiles(),
            filament_index=self.session.filament_index,
        )

    def select_filament(self, message: dict[str, Any]) -> OrcaSnapshot:
        """Take the filament slot chosen on the page and return its snapshot.

        A rejected choice is forgotten so the next read falls back to the
        Orca default instead of silently showing another filament.
        """
        filament = message.get("filament")
        if type(filament) is not int or filament < 0:
            raise CalibrationError("error.filament")
        self.session.filament_index = filament
        return self._selected_snapshot()

    def _selected_snapshot(self) -> OrcaSnapshot:
        try:
            return self.current_snapshot()
        except CalibrationError as error:
            if error.key == "error.filament":
                # A profile change can remove the selected filament. Reject this
                # action and let the next refresh resolve the new mapping.
                self.session.filament_index = None
            raise

    def filament_count_matches(self) -> bool:
        """Compare the live filament slots with the confirmed wizard snapshot."""
        snapshot = self.session.snapshot
        if snapshot is None:
            return True
        return filament_count(orca.host.preset_bundle()) == len(snapshot.filament_names)

    def check_filament_count(self) -> None:
        """Report whether the number of filaments still matches the wizard."""
        try:
            ok = self.filament_count_matches()
        except Exception:  # noqa: BLE001 - a passive check must not replace the current form
            return
        self.post_message({"type": "filament_count", "ok": ok})

    def check_settings(self, message: dict[str, Any]) -> None:
        """Compare a form's confirmed revision with the current Orca revision.

        Repair a hidden view that missed the latest shared state first. A
        failed passive check during project transitions leaves the form
        intact. The next focus or lifecycle event can check again.
        """
        base_revision = message.get("base_revision")
        try:
            # A hidden WebView may have missed a peer's update. Bring it back
            # to the already-confirmed snapshot before checking for new changes.
            confirmed = self.session.snapshot
            if (
                confirmed is not None
                and base_revision != self.session.form_state["settings_revision"]
            ):
                self.post_message(self.session.state_message("shared_state"))
                base_revision = self.session.form_state["settings_revision"]
            revision = self.current_snapshot().revision()
        except Exception:  # noqa: BLE001 - isolate native host failures at the WebView boundary
            # The host may be between projects. The next event or focus checks
            # again; a passive probe should not replace an existing form error.
            return
        self.post_message(
            {"type": "settings_check", "revision": revision, "base_revision": base_revision},
        )

    def send_error(self, error: CalibrationError, catalog: dict[str, str]) -> None:
        """Include a retry label in case the view has not received its catalog yet."""
        self.post_message(
            {
                "type": "errors",
                "items": [self.localized_error(error, catalog)],
                "refresh_label": catalog["refresh"],
            },
        )

    @staticmethod
    def localized_error(error: CalibrationError, catalog: dict[str, str]) -> dict[str, Any]:
        """Serialize a catalog error with its optional form field key."""
        return {"field": error.field, "message": format_message(catalog, error.key, **error.values)}

    def require_empty_project(self, catalog: dict[str, str]) -> bool:
        """Return whether G-code can replace the current view without losing models.

        Orca's G-code viewer loads a new project. Warn separately and block
        export if a model exists anywhere in the current project.
        """
        # The native G-code viewer resets the project, so check every plate.
        if not orca.host.model().objects():
            return True
        orca.host.ui.message(catalog["error.occupied"], title=catalog["title"], icon="warning")
        self.send_error(CalibrationError("error.occupied"), catalog)
        return False

    def _handle_local_action(self, action: str, message: dict[str, Any]) -> bool:
        if action == "open_methodology":
            self.open_methodology()
            return True
        if action == "open_support":
            self.open_support(message.get("site"))
            return True
        if action == "check_settings":
            self.check_settings(message)
            return True
        if action == "filament_count":
            if self.refresh_filament_count:
                self.check_filament_count()
            return True
        if action in {"edit_draft", "clear_draft"}:
            self.session.edit_draft(
                self,
                action,
                message.get("key"),
                message.get("value"),
                message.get("edit_id"),
            )
            return True
        return False

    def _action_snapshot(self, action: str, message: dict[str, Any]) -> OrcaSnapshot:
        if action == "select_filament":
            return self.select_filament(message)
        if self.session.snapshot is not None and action in KEEP_CONFIRMED_SETTINGS:
            return self.session.snapshot
        return self._selected_snapshot()

    def _process_action(
        self,
        action: str,
        message: dict[str, Any],
        catalog: dict[str, str],
        preferences: TranslationState,
        host: HostLocale,
        translation_loaded: bool,
    ) -> None:
        use_confirmed = self.session.snapshot is not None and action in KEEP_CONFIRMED_SETTINGS
        snapshot = self._action_snapshot(action, message)
        revision = snapshot.revision()
        base_revision = message.get("base_revision")
        if action in {"inspect", "generate"} and base_revision and revision != base_revision:
            # Settings may have changed since the last passive check.
            # Do not generate a job with values the form has not shown.
            self.post_message(
                {
                    "type": "settings_check",
                    "revision": revision,
                    "base_revision": base_revision,
                    "requires_refresh": True,
                },
            )
            return
        if action == "preview":
            self.calculate(message, action, snapshot, catalog)
            return
        if action in {"language", "translation", "clear_translations"}:
            notify_language_changed(self)
        self._publish_state(
            snapshot,
            revision,
            catalog,
            preferences,
            host,
            translation_loaded,
        )
        if use_confirmed:
            self.check_settings({"base_revision": revision})
        if action == "generate" and not self.require_empty_project(catalog):
            return
        if action in {"inspect", "generate"}:
            self.calculate(message, action, snapshot, catalog)

    def on_message(self, message: Any) -> None:
        """Handle a browser action, reporting failures with the selected catalog.

        Resume displays the last confirmed values. Refresh adopts the live
        profile. Inspect and generate refuse settings that changed since
        the view last displayed them, so generation uses reviewed values.
        """
        if not isinstance(message, dict) or not isinstance(message.get("type"), str):
            return
        action = message["type"]
        if isinstance(message.get("webview_locale"), str):
            self.webview_locale = message["webview_locale"]
        if self._handle_local_action(action, message):
            return
        if action not in KEEP_CONFIRMED_SETTINGS | {
            "refresh",
            "inspect",
            "generate",
            "select_filament",
            "preview",
        }:
            return
        if action == "refresh" and message.get("reload_plate_map"):
            with suppress(Exception):
                current_profiles(refresh=True)
        catalog = messages(self.catalogs, "en", "auto", {})
        try:
            storage = TranslationPreferences(orca.host.plugin.storage(), self.preferences_filename)
            preferences = storage.read()
            host = host_locale(orca.host, message.get("webview_locale"))
            selected_language = preferences.get("language", "auto")
            catalog = messages(
                self.catalogs,
                host.language,
                selected_language,
                preferences["custom"],
            )
            translation_loaded = storage.apply_action(preferences, action, message, self.catalogs)
            catalog = messages(
                self.catalogs,
                host.language,
                preferences["language"],
                preferences["custom"],
            )

            self._process_action(
                action,
                message,
                catalog,
                preferences,
                host,
                translation_loaded,
            )
        except CalibrationError as error:
            self.send_error(error, catalog)
        except Exception as error:  # noqa: BLE001 - isolate native host failures at the WebView boundary
            self.send_error(
                CalibrationError("error.runtime", detail=str(error) or type(error).__name__),
                catalog,
            )

    def open_methodology(self) -> None:
        """Open the controller's fixed K3D article in the system browser.

        Orca may ask for permission to start the browser. Use the URL from
        the controller so a browser message cannot supply a launch target.
        """
        url = self.methodology_url
        if url is None:
            return
        try:
            if webbrowser.open_new_tab(url):
                return
        except (OSError, webbrowser.Error):
            pass
        catalog = self.session.form_state.get("catalog", self.catalogs["en"])
        self.post_message(
            {
                "type": "status",
                "message": format_message(catalog, "methodology.unavailable", url=url),
            },
        )

    def open_support(self, site: Any) -> None:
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
        self.post_message(
            {
                "type": "status",
                "message": format_message(catalog, "support.unavailable", url=url),
            },
        )

    def refresh_language(self) -> None:
        """Re-render this open page after another calibrator changed the language."""
        snapshot = self.session.snapshot
        form_state = self.session.form_state
        if snapshot is None or not form_state:
            return
        storage = TranslationPreferences(orca.host.plugin.storage(), self.preferences_filename)
        preferences = storage.read()
        host = host_locale(orca.host, self.webview_locale)
        catalog = messages(
            self.catalogs,
            host.language,
            preferences["language"],
            preferences["custom"],
        )
        revision = form_state.get("settings_revision") or snapshot.revision()
        self._publish_state(snapshot, revision, catalog, preferences, host, False)

    def _publish_state(
        self,
        snapshot: OrcaSnapshot,
        revision: str,
        catalog: dict[str, str],
        preferences: TranslationState,
        host: HostLocale,
        translation_loaded: bool,
    ) -> None:
        """Store the rendered settings and broadcast changes to both open views."""
        if snapshot.tool_count < 2:
            self.write_tool_probe()
        custom = preferences["custom"]
        locale = normalize_locale(
            host.language if preferences["language"] == "auto" else preferences["language"],
        )
        base_locale = locale.split("-")[0]
        if locale not in custom and base_locale not in custom and base_locale not in self.catalogs:
            locale = "en"
        form_state = {
            "fields": field_schema(self.fields),
            "firmwares": list(self.session.fields_by_key["firmware"].choices),
            "catalog": catalog,
            "guidance_field": self.guidance_field,
            "methodology_url": self.methodology_url,
            "language": preferences["language"],
            "locale": locale,
            "languages": language_choices(custom),
            "auto_language_label": host.label,
            "has_translations": bool(custom),
            "profile": [
                snapshot.printer_name,
                snapshot.process_name,
                snapshot.plate_name,
            ],
            "filament_index": snapshot.filament_index,
            "filament_names": list(snapshot.filament_names),
            "filament_count": len(snapshot.filament_names),
            "filament_tools": list(snapshot.filament_tools),
            "tool_index": snapshot.tool_index,
            "tool_count": snapshot.tool_count,
            "tool_diameters": list(snapshot.tool_diameters),
            "nozzle_diameter_mm": snapshot.tool_diameters[snapshot.tool_index],
            "filament_name": snapshot.filament_names[snapshot.filament_index],
            "multiple_filaments": len(snapshot.filament_names) > 1,
            "values": {key: list(value) for key, value in snapshot.values.items()},
            "settings_revision": revision,
        }
        state_changed = form_state != self.session.form_state
        self.session.snapshot = snapshot
        self.session.form_state = form_state
        self.session.views.add(self)
        self.post_message(self.session.state_message(translation_loaded=translation_loaded))
        if state_changed:
            self.session.notify_other_views(self, self.session.state_message("shared_state"))

    def calculate(
        self,
        message: dict[str, Any],
        action: str,
        snapshot: OrcaSnapshot,
        catalog: dict[str, str],
    ) -> None:
        """Validate and return the plan, then export it on a confirmed generation request."""
        if snapshot.belt_printer:
            raise CalibrationError("error.belt")
        overrides = message.get("overrides")
        resolved = resolve_fields(
            self.fields,
            snapshot.values,
            overrides if isinstance(overrides, dict) else {},
        )
        values, errors = resolved.values, resolved.errors
        if errors:
            self.post_message(
                {
                    "type": "errors",
                    "items": [self.localized_error(error, catalog) for error in errors],
                },
            )
            return
        output = self.build_output(values, snapshot)
        plan_id = sha256(output.gcode.encode("utf-8")).hexdigest()
        requires_confirmation = bool(
            output.omitted_count or any(note.blocking for note in output.warnings),
        )
        self.post_message(
            {
                "type": "samples",
                "plan_id": plan_id,
                "omitted": output.omitted_count,
                "preview": action == "preview",
                "columns": list(output.samples.columns),
                "rows": [list(row) for row in output.samples.rows],
                "secondary": (
                    {
                        "columns": list(output.secondary.columns),
                        "rows": [list(row) for row in output.secondary.rows],
                    }
                    if output.secondary is not None
                    else None
                ),
                "notes": [
                    format_message(catalog, note.key, **note.values) for note in output.notes
                ],
                "warnings": [
                    format_message(catalog, note.key, **note.values) for note in output.warnings
                ],
                "requires_confirmation": requires_confirmation,
                **output.extra,
            },
        )
        if action != "generate" or (
            requires_confirmation and plan_id != message.get("accepted_plan_id")
        ):
            return
        if not self.require_empty_project(catalog):
            return
        self.publish_job(output, catalog)

    @staticmethod
    def write_tool_probe() -> None:
        """Record why the page sees a single extruder, for a bug report.

        Only the profile keys that declare extruders are written, and only
        while the count is one, so a multi-extruder printer never produces it.
        """
        keys = (
            "nozzle_diameter",
            "extruder_printable_height",
            "filament_map",
            "extruder_offset",
            "printer_extruder_id",
            "single_extruder_multi_material",
        )
        try:
            bundle = orca.host.preset_bundle()
            probe = {key: bundle.full_config_value(key) for key in keys}
            probe["printer"] = bundle.current_printer_preset().name
            path = Path(orca.host.plugin.storage()) / "tool_probe.json"
            path.write_text(
                json.dumps(probe, ensure_ascii=False, indent=2, default=str),
                encoding="utf-8",
            )
        except Exception:  # noqa: BLE001 - diagnostics must never break the form
            return

    def publish_job(self, output: CalibrationOutput, catalog: dict[str, str]) -> None:
        """Write a completed job and open it in Preview.

        A calibrator whose machine start and end G-code must come from the
        slicer overrides this to hand the body to a slicing step instead.
        """
        path = save_job(orca.host.plugin.storage(), output.gcode, output.filename_prefix)
        try:
            self.show_preview(path)
        except (OSError, RuntimeError) as error:
            self.post_message(
                {
                    "type": "status",
                    "message": format_message(catalog, "result.saved", path=path),
                    "detail": str(error),
                },
            )
        else:
            self.post_message(
                {"type": "status", "message": format_message(catalog, "result.ready", path=path)},
            )

    def build_output(self, values: Values, snapshot: OrcaSnapshot) -> CalibrationOutput:
        """Calculate a job from validated configuration and its source profile."""
        raise NotImplementedError

    def show_preview(self, path: Path) -> None:
        """Request that this Orca window opens a completed calibration job."""
        open_in_current_preview(path)
