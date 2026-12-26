"""Exercise the packaged catalog, standalone forms and shared Orca state."""

import json
import re
import tomllib
from math import pi
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch
from zipfile import ZipFile

import orca
import pytest
from build_wheel import PLUGIN
from k3d_kalibrators import K3DKalibratorsPlugin
from k3d_kalibrators.accuracy.integration.storage import AccuracyStorage
from k3d_kalibrators.accuracy.ui.page import AccuracyPage
from k3d_kalibrators.max_flowrate.pipeline import MaxFlowratePipeline
from k3d_kalibrators.max_flowrate.ui.page import MaxFlowratePage
from k3d_kalibrators.pressure_advance.ui.page import PressureAdvancePage
from k3d_kalibrators.retraction.ui.page import RetractionPage
from k3d_kalibrators.ui.router import CalibratorsPage
from plugin_fixture import View

RU = "ru-RU"


class Catalog(View[CalibratorsPage]):
    def open(self, key: str) -> int:
        reply = self.send("open", key=key)
        assert reply["type"] == "route"
        assert reply["key"] == key
        return reply["route_id"]

    def route(self, route_id: int, action: str, **payload: Any) -> dict[str, Any]:
        reply = self.send("route_message", route_id=route_id, payload={"type": action, **payload})
        assert reply["route_id"] == route_id
        return reply["payload"]


pytestmark = pytest.mark.usefixtures("profile")


@pytest.fixture
def catalog() -> Catalog:
    return Catalog(CalibratorsPage())


def test_registration() -> None:
    plugin: Mock = vars(orca)["plugin"]
    plugin.assert_called_once_with(K3DKalibratorsPlugin)
    with patch.object(orca, "register_capability", create=True) as register:
        K3DKalibratorsPlugin().register_capabilities()
    assert [call.args[0] for call in register.call_args_list] == [
        CalibratorsPage,
        MaxFlowratePipeline,
    ]
    assert CalibratorsPage().get_name() == MaxFlowratePipeline().get_name() == "K3D Kalibrators"


@pytest.mark.parametrize(
    ("page_type", "script"),
    [
        (CalibratorsPage, "showRoute"),
        (MaxFlowratePage, "mountPage"),
        (PressureAdvancePage, "orcaBridge"),
        (RetractionPage, "mountPage"),
        (AccuracyPage, "mountPage"),
    ],
)
def test_embedded_assets(
    page_type: type[orca.pages.PagesPluginCapabilityBase],
    script: str,
) -> None:
    html = page_type().get_ui()
    assert "<style>" in html
    assert "<script>" in html
    assert script in html
    assert "<!-- page.js -->" not in html


def test_catalog_templates() -> None:
    html = CalibratorsPage().get_ui()
    for key in ("max-flowrate", "pressure-advance", "retraction", "accuracy"):
        assert f'<template id="calculator-{key}">' in html
    assert re.search(r'attachShadow\(\{\s*mode:\s*"open"\s*\}\)', html)
    assert 'id="choices" role="tablist"' in html
    for key in ("choices-shell", "update-link", "update-link-text", "step-settings", "tool-select"):
        assert f'id="{key}"' in html
    assert 'class="step-state"' in html
    assert 'id="back"' not in html
    assert "iframe" not in html
    assert "<!-- calculator templates -->" not in html


def test_catalog_choices_and_releases(catalog: Catalog) -> None:
    with (PLUGIN / "pyproject.toml").open("rb") as source:
        version = tomllib.load(source)["project"]["version"]
    choices = catalog.send("ready", locale=RU)
    assert choices["type"] == "choices"
    assert [(item["key"], item["hidden"]) for item in choices["items"]] == [
        ("pressure-advance", False),
        ("max-flowrate", False),
        ("retraction", True),
        ("accuracy", True),
    ]
    assert not choices["items"][0]["in_development"]
    assert choices["strings"]["title"] == "K3D Kalibrators"
    assert choices["strings"]["update.available"] == "Есть обновление"
    assert choices["version"] == version
    assert choices["releases_url"] == "https://github.com/dmitry-sorkin/k3d-orca-plugins/releases"
    assert (
        choices["releases_api"]
        == "https://api.github.com/repos/dmitry-sorkin/k3d-orca-plugins/releases?per_page=100"
    )
    with patch("webbrowser.open_new_tab", return_value=True) as opened:
        catalog.page.on_message({"type": "open_releases"})
    opened.assert_called_once_with(choices["releases_url"])


def test_accuracy_controls_and_language() -> None:
    view = View(AccuracyPage())
    html = view.page.get_ui()
    for key in ("capture", "zero-contour", "delete-run"):
        assert f'id="{key}"' in html
    assert 'class="preferences-content panel"' in html
    assert "<!-- calibration heading -->" not in html
    assert 'aria-describedby="contour-explanation contour-delta"' in html
    strings = view.send("ready", webview_locale=RU)["strings"]
    assert strings["title"] == "Точность печати K3D"
    assert "к исходному контуру Orca" in strings["contour_explanation"]


@pytest.mark.parametrize(
    ("key", "page_type", "article", "field", "value"),
    [
        ("pressure-advance", PressureAdvancePage, "la", "goal", "flow"),
        ("max-flowrate", MaxFlowratePage, "max_flowrate", "nozzle_temperature_c", "215"),
        ("retraction", RetractionPage, "retractions", "retract_length_top_mm", "0"),
    ],
)
def test_routes_share_drafts_and_use_fixed_methodology_links(
    catalog: Catalog,
    key: str,
    page_type: type[orca.pages.PagesPluginCapabilityBase],
    article: str,
    field: str,
    value: str,
) -> None:
    view = View(page_type())
    assert 'id="generate"' in view.page.get_ui()
    assert 'id="methodology"' in view.page.get_ui()
    route = catalog.open(key)
    state = catalog.route(route, "resume", webview_locale=RU)
    assert state["type"] == "state"
    assert state["methodology_url"] == f"https://k3d.tech/calibrations/{article}/"
    with patch("webbrowser.open_new_tab", return_value=True) as opened:
        catalog.page.on_message(
            {
                "type": "route_message",
                "route_id": route,
                "payload": {"type": "open_methodology", "url": "https://example.com"},
            },
        )
    opened.assert_called_once_with(state["methodology_url"])
    catalog.page.on_message(
        {
            "type": "route_message",
            "route_id": route,
            "payload": {"type": "edit_draft", "key": field, "value": value},
        },
    )
    view.send("resume", webview_locale=RU)
    assert view.messages[-2]["draft"] == {field: value}
    view.page.on_unload()


def test_retraction_keeps_zero_override(catalog: Catalog) -> None:
    route = catalog.open("retraction")
    catalog.route(route, "resume", webview_locale=RU)
    results = catalog.route(
        route,
        "inspect",
        webview_locale=RU,
        overrides={"bed_temperature_c": 60, "retract_length_top_mm": "0"},
    )
    assert results["columns"] == ["segment", "z", "retract_length", "retract_speed"]
    assert results["rows"][-1] == [10, 27.25, 0, 30]


def test_hidden_and_stale_routes_cannot_trigger_actions(catalog: Catalog, host: Mock) -> None:
    flow = View(MaxFlowratePage())
    assert catalog.open("pressure-advance") == 1
    assert catalog.open("max-flowrate") == 2
    catalog.route(2, "refresh", webview_locale=RU)
    flow.send("resume", webview_locale=RU)
    assert catalog.open("pressure-advance") == 1
    flow.page.on_message({"type": "edit_draft", "key": "nozzle_temperature_c", "value": "245"})
    assert catalog.last["route_id"] == 2
    assert catalog.last["payload"]["draft"] == {"nozzle_temperature_c": "245"}
    hidden = {"type": "route_message", "route_id": 2, "payload": {"type": "generate"}}
    count = len(catalog.messages)
    host.plugin.storage.reset_mock()
    catalog.page.on_message(hidden)
    host.plugin.storage.assert_not_called()
    assert len(catalog.messages) == count
    assert catalog.open("max-flowrate") == 2
    assert catalog.open("retraction") == 3
    assert catalog.open("accuracy") == 4
    catalog.send("ready", locale=RU)
    assert catalog.open("max-flowrate") == 5
    count = len(catalog.messages)
    catalog.page.on_message(hidden)
    flow.page.on_message({"type": "edit_draft", "key": "nozzle_temperature_c", "value": "260"})
    assert len(catalog.messages) == count


def test_flow_refresh_keeps_manual_draft(
    catalog: Catalog,
    host: Mock,
    profile: dict[str, Any],
) -> None:
    flow = View(MaxFlowratePage())
    route = catalog.open("max-flowrate")
    state = catalog.route(route, "refresh", webview_locale=RU)
    assert host.plugin.storage.called
    assert state["type"] == "state"
    assert state["profile"][0] == "Test Printer"
    assert state["firmwares"] == ["marlin", "klipper", "rrf"]
    draft = {"nozzle_temperature_c": "215"}
    flow.send("resume", webview_locale=RU)
    catalog.page.on_message(
        {
            "type": "route_message",
            "route_id": route,
            "payload": {"type": "edit_draft", "key": "nozzle_temperature_c", "value": "215"},
        },
    )
    profile["nozzle_temperature_initial_layer"] = [240]
    check = flow.send("resume", webview_locale=RU)
    assert flow.messages[-2]["values"]["nozzle_temperature_c"][0] == 210
    assert flow.messages[-2]["draft"] == draft
    assert check["type"] == "settings_check"
    assert check["revision"] != state["settings_revision"]
    flow.send("refresh", webview_locale=RU)
    updated = catalog.last["payload"]
    assert updated["type"] == "shared_state"
    assert updated["values"]["nozzle_temperature_c"][0] == 240
    assert updated["draft"] == draft
    assert (
        catalog.route(route, "check_settings", base_revision=updated["settings_revision"])["type"]
        == "settings_check"
    )


def test_translation_and_language_updates_reach_other_views(
    catalog: Catalog,
    storage: Path,
) -> None:
    flow = View(MaxFlowratePage())
    route = catalog.open("max-flowrate")
    catalog.route(route, "refresh", webview_locale=RU)
    flow.send("resume", webview_locale=RU)
    custom = {"locale": "ru", "strings": {"title": "Проверка перевода"}}
    catalog.route(route, "translation", text=json.dumps(custom))
    assert flow.last["catalog"]["title"] == "Проверка перевода"
    path = storage / "language.json"
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "language": "ru",
        "custom": {"ru": custom["strings"]},
    }
    flow.send("clear_translations", webview_locale=RU)
    assert (
        catalog.last["payload"]["catalog"]["title"] == "Калибровка максимального объёмного расхода"
    )
    others = [View(PressureAdvancePage()), View(RetractionPage()), View(AccuracyPage())]
    for view in others:
        view.send("ready" if isinstance(view.page, AccuracyPage) else "resume", webview_locale=RU)
        view.messages.clear()
    flow.send("language", language="en", webview_locale=RU)
    assert json.loads(path.read_text(encoding="utf-8"))["language"] == "en"
    for view in others:
        assert view.latest("state")["language"] == "en"


@pytest.mark.parametrize(
    ("field", "invalid", "valid", "error"),
    [
        (
            "deretract_speed_mm_s",
            "0,5",
            "0",
            {"key": "error.range_or_zero", "values": {"minimum": 1, "maximum": 300}},
        ),
        (
            "bed_polygon",
            "[[0,0],[1,1],[0,1],[1,0]]",
            "[[0,0],[220,0],[220,220],[0,220]]",
            {"key": "error.polygon", "values": {}},
        ),
        (
            "bed_polygon",
            "0x0,40x40,0x50,50x0",
            "0x0,220x0,220x220,0x220",
            {"key": "error.polygon", "values": {}},
        ),
        (
            "bed_exclusions",
            '["10x10","20x20","10x20","20x10"]',
            '["10x10","20x10","20x20","10x20"]',
            {"key": "error.polygon", "values": {}},
        ),
    ],
    ids=["speed", "json-bed", "orca-bed", "orca-exclusions"],
)
def test_draft_validation_synchronizes_views(
    catalog: Catalog,
    field: str,
    invalid: str,
    valid: str,
    error: dict[str, Any],
) -> None:
    flow = View(MaxFlowratePage())
    catalog.route(catalog.open("max-flowrate"), "refresh", webview_locale=RU)
    flow.send("resume", webview_locale=RU)
    assert flow.send("edit_draft", key=field, value=invalid, edit_id=1) == {
        "type": "draft_validation",
        "field": field,
        "edit_id": 1,
        "error": error,
    }
    assert catalog.last["payload"]["draft_errors"] == {field: error}
    flow.send("resume", webview_locale=RU)
    assert flow.messages[-2]["draft_errors"] == {field: error}
    assert flow.send("edit_draft", key=field, value=valid, edit_id=2)["error"] is None
    assert catalog.last["payload"]["draft_errors"] == {}
    flow.page.on_message({"type": "clear_draft"})
    assert catalog.last["payload"] == {"type": "draft", "draft": {}, "draft_errors": {}}


def test_accuracy_notifications_follow_applied_run_across_views(
    catalog: Catalog,
    host: Mock,
    storage: Path,
) -> None:
    router = catalog.page
    notify = host.ui.push_notification
    lifecycle = orca.LifecycleEvent
    accuracy_page = AccuracyPage()
    host.app_info.return_value = {"language": "en_US"}
    state = catalog.route(
        catalog.open("accuracy"),
        "language",
        language="ru",
        webview_locale="en-US",
    )
    run_storage = AccuracyStorage(storage)
    run = {
        "id": "a" * 32,
        "created": "2026-01-01",
        "verified": False,
        "applied": False,
        "profile": {
            "printer": "Test Printer",
            "filament": "Test Filament",
            "nozzle": 0.4,
            "tool": 1,
        },
        "baseline_contour": 0.0,
        "before": {item["code"]: item["nominal_mm"] for item in state["dimensions"]},
        "correction": {"scale_x": 1.02, "scale_y": 1.03, "contour_mm": 0.0},
    }
    run_storage.save_run(run)
    router.on_message({"type": "open", "key": "max-flowrate"})
    instance = SimpleNamespace(
        printable=True,
        id=lambda: 1,
        scaling_factor=Mock(return_value=(1, 1, 1)),
    )
    model_objects = [
        SimpleNamespace(
            name="Cube",
            is_mm_painted=lambda: False,
            config_value=Mock(return_value=None),
            volumes=list,
            instances=lambda: [instance],
        ),
    ]
    host.model.return_value.objects.return_value = model_objects
    router.on_lifecycle_event(lifecycle.ObjectTransformed, None)
    notify.assert_not_called()
    run_storage.save_run(run | {"applied": True})
    router.on_lifecycle_event(lifecycle.SliceStarted, None)
    notify.assert_not_called()
    router.on_lifecycle_event(lifecycle.ObjectTransformed, None)
    assert (
        "поправки отличаются" in notify.call_args.args[1]
    )  # Enabling the tab must not duplicate a notification from the same edit.
    accuracy_page.on_lifecycle_event(lifecycle.ObjectTransformed, None)
    notify.assert_called_once()
    instance.scaling_factor.return_value = (1.02, 1.03, 1)
    accuracy_page.on_lifecycle_event(lifecycle.ObjectTransformed, None)
    notify.assert_called_once()
    accuracy_page.on_message(
        {"type": "language", "language": "auto", "webview_locale": "en-US"},
    )
    host.app_info = lambda: {"language": "ru_RU"}
    instance.scaling_factor.return_value = (1, 1, 1)
    accuracy_page.on_lifecycle_event(lifecycle.ObjectTransformed, None)
    assert notify.call_count == 2
    assert "поправки отличаются" in notify.call_args.args[1]
    check_renamed_project(router, host, instance, run_storage)


def check_renamed_project(
    router: CalibratorsPage,
    host: Mock,
    instance: SimpleNamespace,
    run_storage: AccuracyStorage,
) -> None:
    model_objects = host.model.return_value.objects.return_value
    notify = host.ui.push_notification
    lifecycle = orca.LifecycleEvent
    # A part override takes precedence over the object filament.
    # The renamed file is recognized by the embedded marker.
    marker = "b" * 32
    rotated = Mock(return_value=(0, 0, 0))
    instance.offset = lambda: (10, 20, 15)
    instance.rotation = rotated
    instance.scaling_factor.return_value = (1.02, 1.03, 2)
    model_objects[0].config_value = {"extruder": 2}.get
    model_objects[0].volumes = lambda: [
        SimpleNamespace(config_value=Mock(return_value=1)),
    ]
    run_storage.write(
        run_storage.path(marker, ".receipt.json"),
        {
            "entries": [
                {
                    "name": "Cube",
                    "transform": [1.02, 0, 0, 0, 1.03, 0, 0, 0, 1, 10, 20, 15],
                    "contour": 0,
                },
            ],
        },
    )

    def export_marked_project(path: Path) -> None:
        with ZipFile(path, "w") as archive:
            archive.writestr(
                "3D/3dmodel.model",
                f'<model><metadata name="K3DAccuracyReceipt">{marker}'
                "</metadata><resources/></model>",
            )

    export = Mock(side_effect=export_marked_project)
    host.plater = lambda: SimpleNamespace(
        project_path=lambda: "renamed.3mf",
        export_3mf_copy=export,
    )
    notify.reset_mock()
    router.on_lifecycle_event(lifecycle.ObjectTransformed, None)
    notify.assert_not_called()
    rotated.return_value = (0, 0, pi / 2)
    router.on_lifecycle_event(lifecycle.ObjectTransformed, None)
    export.assert_called_once()
    notify.assert_called_once()
