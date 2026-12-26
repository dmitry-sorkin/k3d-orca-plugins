"""Report a calibration failure using a localized message key."""

from typing import Any


class CalibrationError(ValueError):
    """A translatable reason to stop planning, validation or rendering.

            The first argument is a catalog key such as error.bed_fit. Set field
            to a stable form key when the user can fix the error by editing a
            specific input. Keyword arguments supply named translation tokens.
    """

    def __init__(self, key: str, field: str | None = None, **values: Any) -> None:
        super().__init__(key)
        self.key, self.field, self.values = key, field, values
