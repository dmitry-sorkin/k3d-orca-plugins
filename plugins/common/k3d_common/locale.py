"""Read locale preferences and the built-in JSON catalogs shipped in the wheel."""

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

LOCALE_TAG = re.compile(r"[a-zA-Z]{2,3}(?:[-_][a-zA-Z0-9]{2,8})*")
"""Accepted language tags, with an optional region or script component."""


def normalize_locale(tag: str) -> str:
    """Canonicalize case and separators for catalog lookup."""
    return tag.replace("_", "-").lower()


@dataclass(frozen=True)
class HostLocale:
    language: str
    label: str


def host_locale(host: Any, webview_locale: str | None) -> HostLocale:
    """Return the locale and the message key that labels its source.

    Prefer the running Orca UI language from app_info, then the older
    app_language binding. Use the WebView locale when neither provides a
    valid tag, and English when no host or WebView language is available.
    """
    get_app_info = getattr(host, "app_info", None)
    if callable(get_app_info):
        try:
            info = get_app_info()
        except RuntimeError:
            # Orca requires a live UI thread for app_info().
            info = None
        locale = info.get("language") if isinstance(info, dict) else None
        if isinstance(locale, str) and LOCALE_TAG.fullmatch(locale):
            return HostLocale(locale, "auto")
    get_app_language = getattr(host, "app_language", None)
    if callable(get_app_language):
        locale = get_app_language()
        if isinstance(locale, str) and LOCALE_TAG.fullmatch(locale):
            return HostLocale(locale, "auto")
    if isinstance(webview_locale, str) and LOCALE_TAG.fullmatch(webview_locale):
        return HostLocale(webview_locale, "auto.webview")
    return HostLocale("en", "auto.webview")


def load_catalogs(directory: Path) -> dict[str, dict[str, str]]:
    """Load the required English and Russian catalogs from a page's i18n directory."""
    return {
        locale: json.loads((directory / f"{locale}.json").read_text(encoding="utf-8"))
        for locale in ("en", "ru")
    }


def built_in_language(locale: str) -> str:
    """Map an Orca or WebView locale to one of the bundled catalog languages."""
    return "ru" if normalize_locale(locale).split("-")[0] == "ru" else "en"
