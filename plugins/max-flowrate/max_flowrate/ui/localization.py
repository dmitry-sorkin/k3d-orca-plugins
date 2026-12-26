"""Max Flowrate catalogs with the shared locale and translation rules."""

from functools import partial
from pathlib import Path

from ...common.locale import load_catalogs
from ...common.translations import format_message, language_choices
from ...common.translations import messages as catalog_messages
from ...common.translations import read_translation as validate_translation

CATALOGS = load_catalogs(Path(__file__).with_name("i18n"))
"""Default messages, hints and errors for the Max Flowrate page."""

messages = partial(catalog_messages, CATALOGS)
read_translation = partial(validate_translation, CATALOGS)

__all__ = [
    "CATALOGS",
    "format_message",
    "language_choices",
    "load_catalogs",
    "messages",
    "read_translation",
]
