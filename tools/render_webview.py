"""Export catalog and standalone pages with real protocol responses from a temporary wheel."""

import json
from importlib import import_module
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

from build_wheel import ROOT
from plugin_fixture import RecordingPage, installed_plugin


def render() -> None:
    output = ROOT / "build"
    output.mkdir(exist_ok=True)
    with TemporaryDirectory() as directory, installed_plugin() as orca:
        printer = "K3D"
        process = "0.2 mm"
        filaments = ["PLA", "PETG", "ABS"]
        selected_filament = 1
        filament_map = [1, 2, 1]
        inputs = {
            "printer": printer,
            "process": process,
            "filaments": filaments.copy(),
            "selectedFilament": selected_filament,
            "filamentTools": [tool - 1 for tool in filament_map],
        }
        bundle = Mock()
        bundle.current_printer_preset.return_value.name = printer
        bundle.current_process_preset.return_value.name = process
        bundle.current_filament_preset_names.return_value = filaments
        config: dict[str, Any] = {
            "nozzle_diameter": [0.4, 0.6],
            "filament_map": filament_map,
            "filament_diameter": [1.75, 1.75, 1.75],
            "nozzle_temperature_initial_layer": [215, 235, 255],
            "gcode_flavor": "klipper",
            "printable_area": "0x0,235x0,235x235,0x235",
        }
        bundle.full_config_value.side_effect = config.get
        model = SimpleNamespace(
            id=Mock(return_value=1),
            current_plate_index=Mock(return_value=0),
        )
        plater = SimpleNamespace(
            project_path=Mock(return_value=""),
            is_project_dirty=Mock(return_value=True),
            export_3mf_copy=Mock(),
        )
        orca.host = SimpleNamespace(
            plugin=SimpleNamespace(storage=Mock(return_value=directory)),
            preset_bundle=Mock(return_value=bundle),
            model=Mock(return_value=model),
            plater=Mock(return_value=plater),
        )
        orca.pages.PagesPluginCapabilityBase = RecordingPage
        page = import_module("k3d_kalibrators.ui.router").CalibratorsPage()
        (output / "webview.html").write_text(page.get_ui(), encoding="utf-8")
        messages: list[dict[str, Any]] = page.messages

        def exercise(key: str, *actions: dict[str, Any]) -> None:
            page.on_message({"type": "open", "key": key})
            route = messages[-1]["route_id"]
            for payload in actions:
                page.on_message({"type": "route_message", "route_id": route, "payload": payload})

        ready = {"type": "ready", "locale": "en-US"}
        refresh = {"type": "refresh"}
        page.on_message(ready)
        standalone: dict[str, str] = {}
        for key, name in (
            ("pressure-advance", "PressureAdvancePage"),
            ("max-flowrate", "MaxFlowratePage"),
            ("retraction", "RetractionPage"),
            ("accuracy", "AccuracyPage"),
        ):
            module = import_module(f"k3d_kalibrators.{key.replace('-', '_')}.ui.page")
            standalone[key] = getattr(module, name)().get_ui()
            if key == "accuracy":
                exercise(key, {"type": "ready"})
            else:
                exercise(key, refresh, {"type": "select_filament", "filament": selected_filament})
        (output / "standalone.json").write_text(json.dumps(standalone), encoding="utf-8")

        # Reopen every visible wizard after the selected second filament disappears.
        page.on_message(ready)
        config.update(nozzle_diameter=[0.4], filament_map=[1])
        bundle.current_filament_preset_names.return_value = filaments[:1]
        for key in ("pressure-advance", "retraction", "max-flowrate"):
            exercise(key, refresh, refresh)
        page.on_unload()
        fixture = {"inputs": inputs, "messages": messages}
        (output / "messages.json").write_text(json.dumps(fixture), encoding="utf-8")


if __name__ == "__main__":
    render()
