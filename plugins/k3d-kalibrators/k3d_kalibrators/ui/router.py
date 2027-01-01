"""Route calculator components through the catalog Orca Pages callback."""

import json
import threading
import webbrowser
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import orca

from ..accuracy.ui.notifications import ACCURACY_NOTIFICATIONS
from ..catalog import CALIBRATORS, VISIBLE_KEYS, PageController
from ..common.assets import render_page
from ..common.build_info import VERSION
from ..common.compat import override
from ..common.locale import built_in_language, host_locale, load_catalogs
from ..pressure_advance.ui.preview import PressureAdvancePreview
from ..retraction.ui.preview import RetractionPreview

CATALOGS = load_catalogs(Path(__file__).with_name("i18n"))
"""Localized catalog headings, buttons, and calculator labels."""

GITHUB_REPOSITORY = "dmitry-sorkin/k3d-orca-plugins"
RELEASES_URL = f"https://github.com/{GITHUB_REPOSITORY}/releases"
RELEASES_API_URL = f"https://api.github.com/repos/{GITHUB_REPOSITORY}/releases?per_page=100"


@dataclass(frozen=True)
class _Route:
    id: int
    controller: PageController


class CalibratorsPage(orca.pages.PagesPluginCapabilityBase):
    """Own the catalog tabs and the calculator controllers they have opened.

    Switching tabs preserves their controllers and browser panels. Incoming
    actions are accepted only from the selected route. A page reload creates
    new route IDs so messages from an old WebView cannot affect new routes.
    """

    def __init__(self) -> None:
        super().__init__()
        self.pa_preview = PressureAdvancePreview()
        self.retraction_preview = RetractionPreview()
        self.route_sequence = 0
        self.routes: dict[str, _Route] = {}
        self.active_route: _Route | None = None

    @override
    def get_name(self) -> str:
        """Return the stable capability name for the collection tab."""
        return "K3D Kalibrators"

    def get_icon(self) -> str:
        """Return the tab icon bundled with the plugin."""
        return str(Path(__file__).with_name("assets") / "kalibrators.svg")

    @override
    def get_ui(self) -> str:
        """Bundle inactive calculator templates and mount functions into the catalog."""
        templates = "\n".join(
            calibrator.view.template(key) for key, calibrator in CALIBRATORS.items()
        )
        factories = "\n".join(
            f"{json.dumps(key)}: (() => {{\n{calibrator.view.script()}return mountPage;\n}})(),"
            for key, calibrator in CALIBRATORS.items()
        )
        scripts = f"const calculatorMounts = {{\n{factories}\n}};\n"
        return render_page(Path(__file__).with_name("assets"), templates=templates, scripts=scripts)

    def close_routes(self) -> None:
        """Detach opened calculators and invalidate their route IDs."""
        routes = tuple(self.routes.values())
        self.routes.clear()
        self.active_route = None
        for route in routes:
            disconnect = getattr(route.controller, "disconnect", None)
            if disconnect is not None:
                disconnect()

    def open_route(self, key: str) -> None:
        """Activate a calculator, creating its controller on the first visit."""
        calibrator = CALIBRATORS.get(key)
        if calibrator is None:
            return
        route = self.routes.get(key)
        if route is None:
            self.route_sequence += 1
            route_id = self.route_sequence

            def send_to_route(payload: dict[str, Any]) -> None:
                current = self.routes.get(key)
                if current is not None and current.id == route_id:
                    self.post_message(
                        {"type": "route_message", "route_id": route_id, "payload": payload},
                    )

            route = _Route(route_id, calibrator.controller(send_to_route))
            self.routes[key] = route
        self.active_route = route
        self.post_message({"type": "route", "key": key, "route_id": route.id})

    @override
    def on_message(self, message: Any) -> None:
        """Serve catalog choices, navigation, and messages for the active route.

        Calculator actions run in the collection's Orca Pages callback.
        The controller can use plugin storage and project state in this
        context just like its counterpart in the dedicated tab.
        """
        if not isinstance(message, dict):
            return
        action = message.get("type")
        if action == "ready":
            self.close_routes()
            webview_locale = message.get("locale")
            ACCURACY_NOTIFICATIONS.remember_locale(webview_locale)
            language = host_locale(orca.host, webview_locale).language
            language = built_in_language(language)
            strings = CATALOGS[language]
            self.post_message(
                {
                    "type": "choices",
                    "language": language,
                    "strings": strings,
                    "version": VERSION,
                    "releases_url": RELEASES_URL,
                    "releases_api": RELEASES_API_URL,
                    "items": [
                        {
                            "key": calibrator.key,
                            "label": strings[calibrator.key],
                            "in_development": calibrator.in_development,
                            "hidden": calibrator.key not in VISIBLE_KEYS,
                        }
                        for calibrator in CALIBRATORS.values()
                    ],
                },
            )
        elif action == "open_releases":
            with suppress(OSError, webbrowser.Error):
                webbrowser.open_new_tab(RELEASES_URL)
        elif action == "open":
            key = message.get("key")
            if isinstance(key, str):
                self.open_route(key)
        elif (
            action == "route_message"
            and self.active_route is not None
            and message.get("route_id") == self.active_route.id
        ):
            payload = message.get("payload")
            if isinstance(payload, dict):
                ACCURACY_NOTIFICATIONS.remember_locale(payload.get("webview_locale"))
            self.active_route.controller.on_message(payload)

    @override
    def on_lifecycle_event(self, event: Any, context: Any) -> None:
        """Observe slices across tabs and keep project and WebView calls on the UI thread."""
        self.pa_preview.on_lifecycle_event(event, context)
        self.retraction_preview.on_lifecycle_event(event, context)
        if threading.current_thread() is not threading.main_thread():
            return
        ACCURACY_NOTIFICATIONS.on_lifecycle_event(event)
        for route in self.routes.values():
            if route is not self.active_route and not (
                getattr(route.controller, "waiting_for_model", False)
                and event == orca.LifecycleEvent.ObjectAdded
            ):
                continue
            callback = getattr(route.controller, "on_lifecycle_event", None)
            if callback is not None:
                callback(event, context)

    @override
    def on_unload(self) -> None:
        """Release every opened calculator when Orca unloads the collection page."""
        self.close_routes()
