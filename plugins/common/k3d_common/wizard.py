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
                kind = message.get("type") if isinstance(message, dict) else type(message).__name__
                detail = ""
                if isinstance(message, dict) and message.get("type") == "errors":
                    detail = " " + "; ".join(
                        str(item.get("message")) for item in message.get("items", [])
                    )
                elif isinstance(message, dict) and message.get("type") == "status":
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
        if action == "check_plate":
            try:
                empty = self.plate_is_empty()
                own_only = self.plate_has_only_placeholder()
            except Exception as error:  # noqa: BLE001 - the host may be between projects
                self.post_message(
                    {
                        "type": "wizard_check",
                        "step": "plate",
                        "ok": False,
                        "message": format_message(catalog, "wizard.plate.error"),
                        "hint": str(error) or type(error).__name__,
                        **extra,
                    },
                )
                return
            self.post_message(
                {
                    "type": "wizard_check",
                    "step": "plate",
                    "ok": empty,
                    "plate_own_only": own_only,
                    "message": format_message(
                        catalog,
                        "wizard.plate.ok" if empty else "wizard.plate.error",
                    ),
                    "hint": "" if empty else format_message(catalog, "wizard.plate.hint"),
                    **extra,
                },
            )
            return
        try:
            ready = self.pipeline_ready()
        except Exception as error:  # noqa: BLE001 - presets may still be loading
            self.post_message(
                {
                    "type": "wizard_check",
                    "step": "pipeline",
                    "ok": False,
                    "message": format_message(catalog, "wizard.pipeline.error"),
                    "hint": str(error) or type(error).__name__,
                    **extra,
                },
            )
            return
        self.post_message(
            {
                "type": "wizard_check",
                "step": "pipeline",
                "ok": ready,
                "message": format_message(
                    catalog,
                    "wizard.pipeline.ok" if ready else "wizard.pipeline.error",
                ),
                "hint": "" if ready else format_message(catalog, "wizard.pipeline.hint"),
                **extra,
            },
        )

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
            self.post_message(
                {
                    "type": "wizard_check",
                    "step": "plate",
                    "ok": False,
                    "message": format_message(catalog, "wizard.plate.occupied"),
                    "hint": format_message(catalog, "wizard.plate.hint"),
                },
            )
            return False
        try:
            ready = self.pipeline_ready()
        except Exception:  # noqa: BLE001 - presets may still be loading
            ready = False
        if not ready:
            self.post_message(
                {
                    "type": "wizard_check",
                    "step": "pipeline",
                    "ok": False,
                    "message": format_message(catalog, "wizard.pipeline.changed"),
                    "hint": format_message(catalog, "wizard.pipeline.hint"),
                },
            )
            return False
        return True
