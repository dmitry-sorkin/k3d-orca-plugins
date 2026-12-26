"""Shared plate, pipeline and pending-body checks for calibration wizards."""

import json
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any

import orca

from .calibrator import CalibrationController
from .compat import override
from .errors import CalibrationError
from .session import CalibrationSession
from .translations import format_message

PIPELINE_KEY = "slicing_pipeline_plugin"
_NAMES = ("k3d calibrators", "k3d kalibrators", "max flowrate")


def pipeline_selected(raw: Any) -> bool:
    """Accept legacy capability names, serialized lists and wheel;;name entries."""
    if isinstance(raw, str):
        if any(name in raw.casefold() for name in _NAMES):
            return True
        if not raw.strip().startswith("["):
            return False
        try:
            raw = json.loads(raw)
        except ValueError:
            return False
    entries = raw if isinstance(raw, (tuple, list)) else [raw]
    names = (str(entry).split(";;")[-1].casefold() for entry in entries)
    return any(alias in name for name in names for alias in _NAMES)


class WizardController(CalibrationController):
    """Keep preparation and validation consistent across both guided tests."""

    body_name: str

    def __init__(
        self,
        post_message: Callable[[dict[str, Any]], None],
        session: CalibrationSession,
    ) -> None:
        super().__init__(self.logged_reply(post_message), session)
        self.footprint: tuple[float, float, float, float] | None = None
        self.model_name = ""
        self.extruder_slot = 1  # One-based filament slot for the placeholder.

    @override
    def on_lifecycle_event(self, event: Any, context: Any) -> None:
        """Refresh preparation even if the event does not change the preset."""
        with suppress(Exception):
            self._report_preparation()
        super().on_lifecycle_event(event, context)

    def _report_preparation(self) -> None:
        self.post_message({"type": "preparation", "prepared": self.preparation_ready()})

    @override
    def on_message(self, message: Any) -> None:
        """Dispatch shared preparation checks before normal form actions."""
        if not isinstance(message, dict) or not isinstance(action := message.get("type"), str):
            return
        if not message.get("poll"):
            self.log_action(action)
        if action in {"check_plate", "check_pipeline"}:
            self.answer_check(action, message.get("check_token"))
        elif action == "preparation_status":
            self._report_preparation()
        elif action == "reset_preparation":
            self._reset_job()
        elif not self._handle_wizard_action(action, message):
            super().on_message(message)

    def _reset_job(self) -> None:
        self.reset_preparation()
        self.post_message({"type": "preparation", "prepared": False})

    def _handle_wizard_action(self, action: str, message: dict[str, Any]) -> bool:
        """Handle actions specific to the calculator before normal form dispatch."""
        raise NotImplementedError

    @staticmethod
    def plate_is_empty() -> bool:
        return not orca.host.model().objects()

    @staticmethod
    def plate_has_only_placeholder() -> bool:
        return False

    @staticmethod
    def pipeline_ready() -> bool:
        return pipeline_selected(orca.host.preset_bundle().full_config_value(PIPELINE_KEY))

    @classmethod
    def prepared_bodies(cls) -> list[Path]:
        """List prepared bodies in this and earlier plugin storage folders."""
        own = Path(orca.host.plugin.storage()) / cls.body_name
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
        """Disarm the next slice by removing every prepared body."""
        for path in cls.prepared_bodies():
            with suppress(OSError):
                path.unlink(missing_ok=True)

    @staticmethod
    @override
    def localized_error(error: CalibrationError, catalog: dict[str, str]) -> dict[str, Any]:
        """Use short field-prefixed messages for numeric wizard input errors."""
        if error.key == "error.range":
            field = catalog.get(f"field.{error.field}", error.field or "")
            if error.values.get("format"):
                message = format_message(catalog, "error.field_format", field=field)
            else:
                message = format_message(
                    catalog,
                    "error.field_range",
                    field=field,
                    minimum=error.values.get("minimum", ""),
                    maximum=error.values.get("maximum", ""),
                )
            return {"field": error.field, "message": message}
        return CalibrationController.localized_error(error, catalog)

    def logged_reply(
        self,
        post: Callable[[dict[str, Any]], None],
    ) -> Callable[[dict[str, Any]], None]:
        """Return a callback that logs the reply type and then sends it."""

        def send(message: dict[str, Any]) -> None:
            if message.get("poll"):
                post(message)
                return
            # Diagnostics must never break a reply
            with suppress(Exception):
                kind = message.get("type")
                detail = ""
                if kind == "errors":
                    detail = " " + "; ".join(
                        str(item.get("message")) for item in message.get("items", [])
                    )
                elif kind == "status":
                    detail = " " + str(message.get("message"))
                self.log_action(f"-> {kind}{detail}")
            post(message)

        return send

    @staticmethod
    def log_action(action: str) -> None:
        """Append one line per wizard action, for diagnosing silence."""
        try:
            directory = Path(orca.host.plugin.storage())
            directory.mkdir(parents=True, exist_ok=True)
            with (directory / "wizard_log.txt").open("a", encoding="utf-8") as stream:
                stream.write(f"{action}\n")
        except Exception:  # noqa: BLE001 - logging must never break the page
            return

    def answer_check(self, action: str, token: Any = None) -> None:
        """Report one preparation check with its error text and a hint."""
        catalog = self.session.form_state.get("catalog", self.catalogs["en"])
        extra = {"check_token": token} if token is not None else {}
        step = "plate" if action == "check_plate" else "pipeline"
        try:
            if step == "plate":
                ready = self.plate_is_empty()
                extra["plate_own_only"] = self.plate_has_only_placeholder()
            else:
                ready = self.pipeline_ready()
        except Exception as error:  # noqa: BLE001 - the host may be between projects
            ready = False
            hint = str(error) or type(error).__name__
        else:
            hint = "" if ready else format_message(catalog, f"wizard.{step}.hint")
        status = "ok" if ready else "error"
        self.post_message(
            {
                "type": "wizard_check",
                "step": step,
                "ok": ready,
                "message": format_message(catalog, f"wizard.{step}.{status}"),
                "hint": hint,
                **extra,
            },
        )

    def confirm_ready(self, catalog: dict[str, str]) -> bool:
        """Recheck in order immediately before publishing, stopping on the first failure."""
        for step, check, failure in (
            ("plate", self.plate_is_empty, "occupied"),
            ("pipeline", self.pipeline_ready, "changed"),
        ):
            # A host failure must block publication just like a failed check.
            with suppress(Exception):
                if check():
                    continue
            self.post_message(
                {
                    "type": "wizard_check",
                    "step": step,
                    "ok": False,
                    "message": format_message(catalog, f"wizard.{step}.{failure}"),
                    "hint": format_message(catalog, f"wizard.{step}.hint"),
                },
            )
            return False
        return True

    def _report_ready(
        self,
        placeholder: Path,
        catalog: dict[str, str],
        *,
        manual: bool = False,
    ) -> None:
        """Confirm the prepared body and show the import path when placement failed."""
        key = "wizard.generate.manual" if manual else "wizard.generate.done"
        self.post_message({"type": "preparation", "prepared": True})
        self.post_message(
            {
                "type": "wizard_done",
                "message": format_message(catalog, key, path=placeholder),
                "hint": format_message(catalog, "wizard.generate.hint"),
                "path": str(placeholder),
            },
        )
