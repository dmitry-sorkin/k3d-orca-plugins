"""Persist a calculator's locale override and uploaded translations."""

import json
from pathlib import Path
from typing import TypedDict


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
            if (isinstance(saved, dict) and isinstance(saved.get("custom"), dict)
                    and isinstance(saved.get("language"), str)):
                return saved
        except (OSError, ValueError):
            pass
        return self.defaults()

    def save(self, preferences: TranslationState) -> None:
        """Replace the previous file only after the new JSON has been written."""
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(preferences, ensure_ascii=False), encoding="utf-8")
        temporary.replace(self.path)
