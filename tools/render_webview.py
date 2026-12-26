"""Export the real catalog and protocol responses from a temporary wheel."""

import json
from importlib import import_module
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

from build_wheel import ROOT
from plugin_fixture import installed_plugin


def render() -> None:
    output = ROOT / "build"
    output.mkdir(exist_ok=True)
    with TemporaryDirectory() as directory, installed_plugin() as orca:
        bundle = Mock()
        bundle.current_printer_preset.return_value.name = "K3D"
        bundle.current_process_preset.return_value.name = "0.2 mm"
        bundle.current_filament_preset_names.return_value = [
            "PLA",
            "PETG",
        ]
        bundle.full_config_value.side_effect = {
            "nozzle_diameter": [0.4, 0.6],
            "filament_map": [1, 2],
            "filament_diameter": [1.75, 1.75],
            "nozzle_temperature_initial_layer": [215, 235],
            "gcode_flavor": "klipper",
            "printable_area": "0x0,235x0,235x235,0x235",
        }.get
        orca.host = SimpleNamespace(
            plugin=SimpleNamespace(storage=Mock(return_value=directory)),
            preset_bundle=Mock(return_value=bundle),
        )
        page = import_module("k3d_kalibrators.ui.router").CalibratorsPage()
        (output / "webview.html").write_text(page.get_ui(), encoding="utf-8")
        messages: list[dict[str, Any]] = []
        page.post_message = messages.append
        page.on_message({"type": "ready", "locale": "en-US"})
        for key in ("pressure-advance", "max-flowrate"):
            page.on_message({"type": "open", "key": key})
            route = page.active_route.id
            for payload in ({"type": "refresh"}, {"type": "select_tool", "tool": 1}):
                page.on_message({"type": "route_message", "route_id": route, "payload": payload})
        page.close_routes()
        (output / "messages.json").write_text(json.dumps(messages), encoding="utf-8")


if __name__ == "__main__":
    render()
