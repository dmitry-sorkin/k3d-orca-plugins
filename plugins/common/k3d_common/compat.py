"""Typing helpers for Orca's Python 3.10 runtime."""

from typing import TYPE_CHECKING, TypeVar

if TYPE_CHECKING:
    from typing_extensions import override as override
else:
    _T = TypeVar("_T")

    def override(method: _T) -> _T:
        return method
