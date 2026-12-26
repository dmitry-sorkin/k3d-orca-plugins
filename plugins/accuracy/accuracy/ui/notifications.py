"""Check the live project and publish one Orca notification per set of discrepancies."""

from math import cos, isclose, sin
from pathlib import Path
from typing import Any
from uuid import uuid4
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

import orca

from ...common.errors import CalibrationError
from ...common.locale import LOCALE_TAG, host_locale
from ...common.preferences import TranslationPreferences
from ...common.translations import format_message, messages
from ..calculation import Correction
from ..integration.project import (
    CONTOUR,
    project_receipt_id,
    receipt_entry,
    same_scale,
    single_filament_slot,
)
from ..integration.storage import AccuracyStorage, saved_correction
from .controller import CATALOGS, profile, project_path, same_material

_events = getattr(orca, "LifecycleEvent", None)
WATCHED_EVENTS = tuple(
    event
    for name in (
        "ProjectOpened",
        "NewProject",
        "PresetSelected",
        "PresetSaved",
        "ObjectAdded",
        "ObjectDeleted",
        "ObjectChanged",
        "ObjectTransformed",
        "ProjectDirtyChanged",
    )
    if (event := getattr(_events, name, None)) is not None
)


def _xy_metric(transform: tuple[float, ...]) -> tuple[float, float, float]:
    """Measure the ellipse made by the two local XY axes in printer XY.

    The row lengths and dot product encode axis swaps and oblique stretches.
    The local Z axis and the handedness of an individual basis vector have no
    effect on this comparison.
    """
    xx, yx, _, xy, yy = transform[:5]
    return xx * xx + xy * xy, yx * yx + yy * yy, xx * yx + xy * yy


def _live_xy_metric(instance: "orca.host.ModelInstance") -> tuple[float, float, float]:
    rotation = getattr(instance, "rotation", None)
    rx, ry, rz = rotation() if callable(rotation) else (0, 0, 0)
    sx, sy, _ = instance.scaling_factor()
    # Orca composes instance Euler rotation as Rz * Ry * Rx (radians).
    cx, cy, cz = cos(rx), cos(ry), cos(rz)
    tx, ty, tz = sin(rx), sin(ry), sin(rz)
    return _xy_metric(
        (
            sx * cz * cy,
            sx * tz * cy,
            0,
            sy * (cz * ty * tx - tz * cx),
            sy * (tz * ty * tx + cz * cx),
        ),
    )


def _is_printable_part(volume: "orca.host.ModelVolume") -> bool:
    """Filter modifier volumes on builds exposing their kind in the host API."""
    predicate = getattr(volume, "is_model_part", None)
    if callable(predicate):
        return predicate()
    kind = getattr(volume, "type", None)
    if callable(kind):
        kind = kind()
    return kind is None or getattr(kind, "name", str(kind)).lower().split(".")[-1] in {
        "model_part",
        "normal_part",
        "0",
    }


def _corrections_by_slot(
    storage: AccuracyStorage,
    bundle: "orca.host.PresetBundle",
) -> dict[int, tuple[dict[str, Any], Correction]]:
    runs = []
    for run in storage.runs():
        if run["correction"] and (run["verified"] or run.get("applied")):
            try:
                runs.append((run, saved_correction(run)))
            except CalibrationError:
                continue
    by_slot = {}
    for index, _ in enumerate(bundle.current_filament_preset_names()):
        live = profile(index)
        match = next((item for item in runs if same_material(item[0]["profile"], live)), None)
        if match:
            by_slot[index + 1] = match
    return by_slot


class AccuracyNotifications:
    """Share the warning state between the catalog and the dedicated Accuracy tab.

    Orca sends lifecycle events only to enabled capabilities. Both pages
    forward them to this observer so either can deliver a notification.
    The warning signature is shared and suppresses duplicate delivery.
    """

    def __init__(self) -> None:
        self.last_warning: tuple[tuple[int, str], ...] | None = None
        self.project_identity: tuple[str, int] | None = None
        self.expected: dict[int, dict[str, Any]] = {}
        self.receipt: dict[str, Any] | None = None
        self.receipt_checked = False
        self.webview_locale: str | None = None

    def remember_locale(self, locale: Any) -> None:
        """Keep a valid WebView locale for hosts without a native language API."""
        if isinstance(locale, str) and LOCALE_TAG.fullmatch(locale):
            self.webview_locale = locale

    def on_lifecycle_event(self, event: Any) -> None:
        """Compare live state after project edits, without subscribing to slicing.

        Run inside an Orca callback for plugin storage access. Fail quietly
        during native project or preset transitions and retry on the next edit.
        """
        if event not in WATCHED_EVENTS:
            return
        try:
            self.check_corrections()
        except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
            return

    def _needs_warning(
        self,
        instance: "orca.host.ModelInstance",
        name: str,
        storage: AccuracyStorage,
        path: str,
        contour: float,
        correction: Correction,
    ) -> bool:
        identifier = instance.id()
        if not self.receipt_checked:
            self.receipt_checked = self._resolve_receipt(storage, path)
        expected = self.expected.get(identifier)
        if expected is None and self.receipt:
            expected = receipt_entry(self.receipt["entries"], name, instance.offset())
            if expected:
                self.expected[identifier] = expected
        if expected:
            bad = not same_scale(
                _live_xy_metric(instance),
                _xy_metric(expected["transform"]),
            ) or not isclose(contour, expected["contour"], abs_tol=1e-5)
        else:
            bad = not isclose(contour, correction.contour_mm, abs_tol=1e-5) or (
                same_scale(instance.scaling_factor()[:2], (1, 1))
                and not same_scale((correction.scale_x, correction.scale_y), (1, 1))
            )
        return bad

    def _missing(
        self,
        storage: AccuracyStorage,
        model: "orca.host.Model",
        path: str,
        bundle: "orca.host.PresetBundle",
        by_slot: dict[int, tuple[dict[str, Any], Correction]],
    ) -> list[tuple[int, str]]:
        missing = []
        global_contour = float(bundle.full_config_value(CONTOUR) or 0)
        for obj in model.objects():
            if obj.name.lower().startswith("k3d_accuracy_test_v8") or obj.is_mm_painted():
                continue
            slot = single_filament_slot(
                obj.config_value("extruder"),
                (
                    volume.config_value("extruder")
                    for volume in obj.volumes()
                    if _is_printable_part(volume)
                ),
            )
            if slot is None or slot not in by_slot:
                continue
            run, correction = by_slot[slot]
            object_contour = obj.config_value(CONTOUR)
            contour = global_contour if object_contour is None else float(object_contour)
            for instance in obj.instances():
                if not instance.printable:
                    continue
                identifier = instance.id()
                bad = self._needs_warning(instance, obj.name, storage, path, contour, correction)
                if bad:
                    missing.append((identifier, run["id"]))
        return missing

    def check_corrections(self) -> None:
        """Show one notification for the current set of unconfirmed instances.

        For our own copies a receipt supplies the expected absolute scale.
        For unrelated projects a default scale or different contour can be
        flagged as unconfirmed, but an intentional manual scale is never
        described as wrong. Runtime instance IDs survive an ordinary move.
        """
        push = getattr(orca.host.ui, "push_notification", None)
        if not callable(push):
            return
        storage = AccuracyStorage(orca.host.plugin.storage())
        model = orca.host.model()
        path = project_path()
        identity = (path, model.id())
        if identity != self.project_identity:
            self.project_identity = identity
            self.last_warning = None
            self.expected.clear()
            self.receipt = storage.receipt(path)
            self.receipt_checked = self.receipt is not None
        bundle = orca.host.preset_bundle()
        by_slot = _corrections_by_slot(storage, bundle)
        missing = self._missing(storage, model, path, bundle, by_slot)
        key = tuple(sorted(missing)) if missing else None
        if not key or key == self.last_warning:
            self.last_warning = key
            return
        saved = TranslationPreferences(orca.host.plugin.storage()).read()
        auto = host_locale(orca.host, self.webview_locale).language
        catalog = messages(CATALOGS, auto, saved["language"], saved["custom"])
        push(
            orca.host.ui.NotificationLevel.WarningNotificationLevel,
            format_message(catalog, "warning.unconfirmed", count=len(missing)),
        )
        self.last_warning = key

    def _resolve_receipt(self, storage: AccuracyStorage, path: str) -> bool:
        """Read a renamed project's marker once, through the native private copy API."""
        exporter = getattr(orca.host.plater(), "export_3mf_copy", None)
        if Path(path).suffix.lower() != ".3mf" or not callable(exporter):
            return True
        if next(storage.root.glob("*.receipt.json"), None) is None:
            # A later apply can create a first receipt; the new project has its own path.
            return True
        temporary = storage.path(uuid4().hex, ".notification.3mf")
        self.receipt_checked = True  # Guard a nested lifecycle event during native export.
        try:
            exporter(str(temporary))
            marker = project_receipt_id(temporary)
            self.receipt = storage.receipt(path, marker)
            return True
        except (OSError, RuntimeError, ValueError, KeyError, BadZipFile, ParseError):
            return False
        finally:
            temporary.unlink(missing_ok=True)


ACCURACY_NOTIFICATIONS = AccuracyNotifications()
"""A single observer for both Pages capabilities in the current plugin runtime."""
