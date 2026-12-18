"""Share a confirmed Orca snapshot and validated manual edits across calculator views."""

import json
from typing import TYPE_CHECKING, Any
from weakref import WeakSet

from .build_info import BUILD_ID
from .errors import CalibrationError
from .forms import Field, parse_field
from .profiles import OrcaSnapshot

if TYPE_CHECKING:
    from .calibrator import CalibrationController


class CalibrationSession:
    """Keep the last confirmed Orca state and pending edits for both views.

    This state lives for the plugin runtime. It survives switching between
    the catalog route and dedicated tab. Native changes are compared to the
    confirmed snapshot until the user explicitly refreshes the form.
    """

    def __init__(self, fields: tuple[Field, ...]) -> None:
        self.fields_by_key = {field.key: field for field in fields}
        self.snapshot: OrcaSnapshot | None = None
        self.tool_index: int | None = None
        """Tool chosen on the page. None keeps the tool Orca maps to the filament."""
        self.form_state: dict[str, Any] = {}
        self.draft: dict[str, bool | str] = {}
        self.draft_errors: dict[str, dict[str, Any]] = {}
        self.views: WeakSet[CalibrationController] = WeakSet()

    def notify_other_views(self, origin: "CalibrationController", message: dict[str, Any]) -> None:
        """Send the state to other open WebViews, excluding the source of the edit."""
        for view in tuple(self.views):
            if view is not origin:
                view.post_message(message)

    def edit_draft(self, origin: "CalibrationController", action: str, key: object, value: object,
                   edit_id: object = None) -> None:
        """Store a raw input edit, remove a single override, or reset the draft.

        Keep the raw text, including incomplete values, and report errors
        from the shared field schema. The edit ID lets the source view
        discard responses superseded by more typing or a reset.
        """
        if action == "clear_draft":
            self.draft.clear()
            self.draft_errors.clear()
        else:
            field = self.fields_by_key.get(key) if isinstance(key, str) else None
            if field is None:
                return
            if value is None:
                self.draft.pop(key, None)
            elif field.kind == "boolean" and type(value) is bool:
                self.draft[key] = value
            elif field.kind != "boolean" and isinstance(value, str) and len(value) <= 200000:
                self.draft[key] = value
            else:
                return
            self.draft_errors.pop(field.key, None)
            if value is not None:
                try:
                    self._validate_draft_value(field, value)
                except CalibrationError as error:
                    self.draft_errors[field.key] = {"key": error.key, "values": error.values}
            if type(edit_id) is int:
                origin.post_message({"type": "draft_validation", "field": field.key, "edit_id": edit_id,
                                     "error": self.draft_errors.get(field.key)})
        self.notify_other_views(origin, {"type": "draft", "draft": dict(self.draft),
                                         "draft_errors": dict(self.draft_errors)})

    @staticmethod
    def _validate_draft_value(field: Field, raw: bool | str) -> None:
        """Decode polygon text before validating the same field as final calculation."""
        value = raw
        if field.kind in {"polygon", "polygons"}:
            try:
                value = json.loads(raw)
            except (ValueError, RecursionError) as error:
                raise CalibrationError("error.polygon", field.key) from error
        parse_field(field, value)

    def state_message(self, kind: str = "state", translation_loaded: bool = False) -> dict[str, Any]:
        """Combine a confirmed snapshot with a copy of the current manual draft."""
        return self.form_state | {
            "type": kind,
            "build": BUILD_ID,
            "draft": dict(self.draft),
            "draft_errors": dict(self.draft_errors),
            "translation_loaded": translation_loaded,
        }
