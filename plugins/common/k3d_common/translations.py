"""Resolve built-in and user-supplied message catalogs."""

import json
import re
from dataclasses import dataclass
from typing import Any

from .errors import CalibrationError
from .locale import LOCALE_TAG, normalize_locale

FORMAT_TOKEN = re.compile(r"\{([a-zA-Z_]\w*)\}")
MAX_TRANSLATION_BYTES = 128_000


def language_choices(custom: dict[str, dict[str, str]]) -> list[str]:
    """Return the sorted union of bundled and user-supplied locales."""
    return sorted({"en", "ru", *custom})


def messages(
    catalogs: dict[str, dict[str, str]],
    app_language: str,
    language_override: str,
    custom: dict[str, dict[str, str]],
) -> dict[str, str]:
    """Merge English, the built-in base language, and custom base and region overrides."""
    locale = normalize_locale(app_language if language_override == "auto" else language_override)
    base = locale.split("-")[0]
    return catalogs["en"] | catalogs.get(base, {}) | custom.get(base, {}) | custom.get(locale, {})


def format_message(catalog: dict[str, str], key: str, **values: Any) -> str:
    """Substitute named tokens in a message, keeping unavailable tokens visible."""
    return FORMAT_TOKEN.sub(
        lambda token: str(values.get(token[1], token[0])),
        catalog.get(key, key),
    )


@dataclass(frozen=True)
class Translation:
    locale: str
    strings: dict[str, str]


def read_translation(catalogs: dict[str, dict[str, str]], raw: str) -> Translation:
    """Parse a user-uploaded JSON catalog with a locale tag and partial message map.

    Accept a UTF-8 BOM. Limit the encoded size, reject unknown keys and
    require the same interpolation tokens as the English catalog. Return a
    normalized locale and raise CalibrationError for a malformed upload.
    """
    try:
        if not isinstance(raw, str) or len(raw.encode("utf-8")) > MAX_TRANSLATION_BYTES:
            raise ValueError
        data = json.loads(raw.removeprefix("\ufeff"))
        if not isinstance(data, dict):
            raise TypeError
        locale, strings = data.get("locale"), data.get("strings")
        if (
            not isinstance(locale, str)
            or not LOCALE_TAG.fullmatch(locale)
            or not isinstance(strings, dict)
        ):
            raise ValueError
        validated = {}
        for key, translated in strings.items():
            if (
                key not in catalogs["en"]
                or not isinstance(translated, str)
                or not translated.strip()
            ):
                raise ValueError
            if set(FORMAT_TOKEN.findall(translated)) != set(
                FORMAT_TOKEN.findall(catalogs["en"][key]),
            ):
                raise ValueError
            validated[key] = translated
        return Translation(normalize_locale(locale), validated)
    except (ValueError, TypeError) as error:
        raise CalibrationError("error.translation") from error
