"""Persist a calculator's locale override and uploaded translations."""

import json
import weakref
from contextlib import suppress
from pathlib import Path
from typing import Any, TypedDict

from .translations import language_choices, read_translation

_LANGUAGE_LISTENERS: "weakref.WeakSet[Any]" = weakref.WeakSet()
"""Live pages that should receive a language change made in another page."""


def register_language_listener(listener: Any) -> None:
    """Register a page controller for cross-calibrator locale updates."""
    _LANGUAGE_LISTENERS.add(listener)


def notify_language_changed(source: Any | None = None) -> None:
    """Refresh every other open page after a shared language change."""
    source_session = getattr(source, "session", None)
    for listener in list(_LANGUAGE_LISTENERS):
        if listener is source:
            continue
        if source_session is not None and getattr(listener, "session", None) is source_session:
            # Other views share one session and receive its normal state update.
            continue
        refresh = getattr(listener, "refresh_language", None)
        if refresh is None:
            continue
        # A hidden page must not break the active one
        with suppress(Exception):
            refresh()


class TranslationState(TypedDict):
    """Contents of language.json in the current Orca plugin's storage."""

    language: str
    """The string "auto" or the selected built-in or custom locale."""

    custom: dict[str, dict[str, str]]
    """User-supplied message overrides indexed by normalized locale."""


class TranslationPreferences:
    """Read and replace the settings file for a particular plugin installation.

    Obtain the storage directory inside a Pages callback. Orca associates it
    with the active plugin invocation.
    """

    def __init__(self, storage: str | Path, filename: str = "language.json") -> None:
        self.path = Path(storage) / filename

    @staticmethod
    def defaults() -> TranslationState:
        """Create default preferences with a fresh translation map."""
        return {"language": "auto", "custom": {}}

    def read(self) -> TranslationState:
        """Load stored preferences, falling back to defaults for an unreadable file."""
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            if (
                isinstance(saved, dict)
                and isinstance(saved.get("custom"), dict)
                and isinstance(saved.get("language"), str)
            ):
                return {"language": saved["language"], "custom": saved["custom"]}
        except (OSError, ValueError):
            pass
        return self.defaults()

    def apply_action(
        self,
        preferences: TranslationState,
        action: str,
        message: dict[str, Any],
        catalogs: dict[str, dict[str, str]],
    ) -> bool:
        """Save explicit language changes once and report a successful import."""
        custom = preferences["custom"]
        if action == "language":
            requested = message.get("language")
            if not isinstance(requested, str) or requested not in [
                "auto",
                *language_choices(custom),
            ]:
                return False
            preferences["language"] = requested
        elif action == "translation":
            translation = read_translation(catalogs, message.get("text", ""))
            custom[translation.locale] = translation.strings
            preferences["language"] = translation.locale
        elif action == "clear_translations":
            preferences.update(self.defaults())
        else:
            return False
        self.save(preferences)
        return action == "translation"

    def save(self, preferences: TranslationState) -> None:
        """Replace the previous file only after the new JSON has been written."""
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(preferences, ensure_ascii=False), encoding="utf-8")
        temporary.replace(self.path)
