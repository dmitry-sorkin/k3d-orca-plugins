"""Plan and write compensation on a native Orca 3MF without changing its meshes.

Orca serializes instance transforms as twelve numbers, with translation in
the last three positions. Settings on an object are shared by all its copies.
That is why an object with copies across plates is skipped as a unit.
"""

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from hashlib import sha256
from math import hypot, isclose, isfinite
from pathlib import Path
from typing import Any, cast
from xml.dom import minidom
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from ..calculation import Correction
from .placement import PrintGeometry

MODEL = "3D/3dmodel.model"
OBJECTS = "Metadata/model_settings.config"
CONFIG = "Metadata/project_settings.config"
CONTOUR = "xy_contour_compensation"
RECEIPT_MARKER = "K3DAccuracyReceipt"
PAINTED_FILAMENT = re.compile(rb"\b(?:[\w]+:)?paint_color\s*=\s*[\"'][^\"']+")


class ProjectError(ValueError):
    """An unsupported or inconsistent project cannot be modified safely."""


def _is_receipt(node: minidom.Node) -> bool:
    # XML nodes can outlive a reload of the embedded Python modules.
    return (
        node.nodeType == node.ELEMENT_NODE
        and node.nodeName == "metadata"
        and cast("minidom.Element", node).getAttribute("name") == RECEIPT_MARKER
    )


def metadata(element: ET.Element) -> dict[str, str]:
    """Read the immediate Orca key/value entries of one XML element."""
    return {item.attrib["key"]: item.attrib["value"] for item in element.findall("metadata")}


def printable_parts(element: ET.Element) -> list[ET.Element]:
    """Select normal parts; Orca modifiers and negative volumes carry no material."""
    return [
        part
        for part in element.findall("part")
        if part.get("subtype", "normal_part") == "normal_part"
    ]


def project_receipt_id(path: Path) -> str | None:
    """Read only the leading root metadata from an Orca project export."""
    with ZipFile(path) as archive, archive.open(MODEL) as model:
        for event, element in ET.iterparse(model, events=("start", "end")):  # noqa: S314 - parse the XML of an Orca-generated project copy
            tag = element.tag.rsplit("}", 1)[-1]
            if event == "start" and tag == "resources":
                break
            if event == "end" and tag == "metadata" and element.get("name") == RECEIPT_MARKER:
                return element.text or ""
    return None


def single_filament_slot(object_slot: Any, part_slots: Iterable[Any]) -> int | None:
    """Resolve the one-based filament slot of all printable parts, or mixed."""
    inherited = int(object_slot or 1) or 1
    assigned = {int(slot or 0) or inherited for slot in part_slots} or {inherited}
    return next(iter(assigned)) if len(assigned) == 1 else None


def receipt_entry(
    entries: Iterable[dict[str, Any]],
    name: str,
    position: tuple[float, ...],
) -> dict[str, Any] | None:
    """Match by name and placement even when Orca reassigns 3MF object IDs."""
    matches = [
        row
        for row in entries
        if row["name"] == name
        and len(position) == 3
        and len(row["transform"]) == 12
        and all(
            isclose(a, b, abs_tol=0.005)
            for a, b in zip(position, row["transform"][9:], strict=True)
        )
    ]
    return matches[0] if len(matches) == 1 else None


def receipt_entry_id(entry: dict[str, Any]) -> str | tuple[str, int]:
    """Identify a receipt row even if the native exporter changes its object ID."""
    return entry.get("id") or (entry["object_id"], entry["index"])


def scale_transform(transform: tuple[float, ...], correction: Correction) -> tuple[float, ...]:
    """Apply printer XY scaling with translation and Z preserved.

    Different X and Y scales on an arbitrary rotation can introduce shear.
    Orca stores scale and rotation separately, so projects that would need
    shear or contain invalid transforms are skipped before writing.
    """
    scaled = tuple(
        value * (correction.scale_x, correction.scale_y, 1)[index % 3] if index < 9 else value
        for index, value in enumerate(transform)
    )
    lengths = scale_values(scaled)
    if (
        not all(isfinite(value) for value in (*scaled, *lengths))
        or min(correction.scale_x, correction.scale_y, *lengths) <= 0
    ):
        raise ProjectError("transform")
    unit_axes = tuple(
        tuple(value / length for value in scaled[index : index + 3])
        for index, length in zip((0, 3, 6), lengths, strict=True)
    )
    for first, second in ((0, 1), (0, 2), (1, 2)):
        if abs(sum(a * b for a, b in zip(unit_axes[first], unit_axes[second], strict=True))) > 1e-7:
            raise ProjectError("rotation")
    return scaled


def scale_values(transform: tuple[float, ...]) -> tuple[float, float, float]:
    """Return magnitudes of the three transformed local basis vectors."""
    return hypot(*transform[:3]), hypot(*transform[3:6]), hypot(*transform[6:9])


def same_scale(one: tuple[float, ...], other: tuple[float, ...]) -> bool:
    """Compare saved and live dimensions accounting for 3MF rounding."""
    return len(one) == len(other) and all(
        isclose(a, b, rel_tol=2e-6, abs_tol=1e-7) for a, b in zip(one, other, strict=True)
    )


@dataclass(frozen=True)
class Instance:
    """A build item associated with a plate and with the settings of its object."""

    object_id: str
    index: int
    transform: tuple[float, ...]
    printable: bool


@dataclass(frozen=True)
class ProjectPlan:
    changes: list[dict[str, Any]]
    skipped: list[dict[str, Any]]


InstanceKey = tuple[str, int]
ReceiptKey = str | InstanceKey


@dataclass(frozen=True)
class _Receipts:
    entries: list[dict[str, Any]]
    live_names: list[str]
    matches: dict[InstanceKey, dict[str, Any]]
    used: set[ReceiptKey]

    def previous(self, key: InstanceKey, name: str) -> dict[str, Any] | None:
        if key in self.matches:
            return self.matches[key]
        same_name = [row for row in self.entries if row["name"] == name]
        if not same_name:
            return None
        first = same_name[0]
        if (
            len(same_name) != 1
            or self.live_names.count(name) != 1
            or (first["object_id"], first["index"]) != key
            or receipt_entry_id(first) in self.used
        ):
            raise ProjectError("changed")
        return first


def _original_scale(
    starting_transform: tuple[float, ...],
    previous: dict[str, Any] | None,
) -> tuple[float, ...]:
    if previous is None:
        return starting_transform
    # Undo only linear scaling. Retain placement and any current rotation.
    factors = [
        base / corrected
        for base, corrected in zip(
            scale_values(previous["base"]),
            scale_values(previous["transform"]),
            strict=True,
        )
    ]
    if any(
        not isclose(factor, 1, abs_tol=1e-10) and not same_scale((actual,), (expected,))
        for factor, actual, expected in zip(
            factors,
            scale_values(starting_transform),
            scale_values(previous["transform"]),
            strict=True,
        )
    ):
        raise ProjectError("changed")
    return tuple(
        value * factors[index // 3] if index < 9 else value
        for index, value in enumerate(starting_transform)
    )


class Project:
    """Read the two Orca XML documents and global settings of a project copy."""

    def __init__(self, path: Path) -> None:
        self.path = path
        with ZipFile(path) as archive:
            self.model = minidom.parseString(archive.read(MODEL))  # noqa: S318 - retain the original XML nodes from the Orca project export
            self.settings = ET.fromstring(archive.read(OBJECTS))  # noqa: S314 - parse the XML of an Orca-generated project copy
            self.config = json.loads(archive.read(CONFIG))
            resources = self.model.getElementsByTagName("resources")[0]
            root = self.model.documentElement
            if root is None:
                raise ProjectError("missing model root")
            self.root = root
            marker = next((node for node in self.root.childNodes if _is_receipt(node)), None)
            self.receipt_id = (
                None
                if marker is None
                else (marker.firstChild.nodeValue if marker.firstChild else "")
            )
            self.geometry = PrintGeometry(path, resources, self.config)
            self.painted = set()
            for obj in resources.getElementsByTagName("object"):
                mesh_files = {
                    component.getAttribute("p:path").lstrip("/")
                    for component in obj.getElementsByTagName("component")
                }
                if any(PAINTED_FILAMENT.search(archive.read(file)) for file in mesh_files if file):
                    self.painted.add(obj.getAttribute("id"))
        self.objects = {obj.attrib["id"]: obj for obj in self.settings.findall("object")}
        self.nodes = {}
        self.instances = {}
        indices = {}
        for item in self.model.getElementsByTagName("build")[0].getElementsByTagName("item"):
            object_id = item.getAttribute("objectid")
            index = indices.get(object_id, 0)
            indices[object_id] = index + 1
            key = object_id, index
            transform = tuple(map(float, item.getAttribute("transform").split()))
            if len(transform) != 12:
                raise ProjectError("transform")
            self.nodes[key] = item
            self.instances[key] = Instance(
                object_id,
                index,
                transform,
                item.getAttribute("printable") != "0",
            )
        self.plates = {}
        for plate in self.settings.findall("plate"):
            plate_index = int(metadata(plate)["plater_id"]) - 1
            self.plates[plate_index] = {
                (values["object_id"], int(values["instance_id"]))
                for values in map(metadata, plate.findall("model_instance"))
            }

    def revision(self) -> str:
        """Fingerprint relevant state and meshes without thumbnails or ZIP times."""
        digest = sha256()
        with ZipFile(self.path) as archive:
            for entry in archive.infolist():
                if entry.filename in {MODEL, OBJECTS, CONFIG} or entry.filename.startswith(
                    "3D/Objects/",
                ):
                    digest.update(f"{entry.filename}:{entry.CRC}:{entry.file_size}\n".encode())
        return digest.hexdigest()

    def contour(self, object_id: str) -> float:
        """Read the effective contour compensation on one object in mm."""
        return float(metadata(self.objects[object_id]).get(CONTOUR, self.config.get(CONTOUR, 0)))

    def filament_slot(self, obj: ET.Element) -> int | None:
        """Return the single filament slot of an object, or None for mixed parts."""
        return single_filament_slot(
            metadata(obj).get("extruder"),
            (metadata(part).get("extruder") for part in printable_parts(obj)),
        )

    def _match_receipts(self, entries: list[dict[str, Any]]) -> _Receipts:
        live_names = [
            metadata(self.objects[item.object_id]).get("name", item.object_id)
            for item in self.instances.values()
        ]
        matches = {}
        used = set()
        # Reserve positions before falling back to an ID; the exporter can
        # compact IDs when models are added or removed.
        for key, item in self.instances.items():
            name = metadata(self.objects[item.object_id]).get("name", item.object_id)
            match = receipt_entry(entries, name, item.transform[9:])
            if match is not None:
                entry_key = receipt_entry_id(match)
                if entry_key not in used:
                    matches[key] = match
                    used.add(entry_key)
        return _Receipts(entries, live_names, matches, used)

    def _skip_reason(
        self,
        object_id: str,
        slots: set[int],
        selected: set[InstanceKey],
    ) -> str | None:
        obj = self.objects[object_id]
        slot = self.filament_slot(obj)
        reason = None
        if object_id in self.painted or slot is None:
            reason = "mixed"
        elif slot not in slots:
            reason = "filament"
        elif any(key[0] == object_id and key not in selected for key in self.instances):
            reason = "shared"
        return reason

    def _printable_instances(self, selected: set[InstanceKey]) -> dict[str, list[Instance]]:
        groups: dict[str, list[Instance]] = {}
        for key, item in self.instances.items():
            if key in selected and item.printable:
                groups.setdefault(item.object_id, []).append(item)
        return groups

    def plan(
        self,
        plate: int,
        slots: set[int],
        correction: Correction,
        receipt: dict[str, Any] | None = None,
        *,
        tool_index: int = 0,
    ) -> ProjectPlan:
        """Return planned instance changes and skipped objects on this plate.

        A receipt records the original and expected scales of completed copies.
        Reapplying those corrections reuses the original scales. A manually
        changed, ambiguous scale is left alone to avoid multiplying it twice.
        """
        selected = self.plates.get(plate, set())
        entries = (receipt or {}).get("entries", [])
        receipts = self._match_receipts(entries)
        changes: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        for object_id, items in self._printable_instances(selected).items():
            obj = self.objects[object_id]
            name = metadata(obj).get("name", object_id)
            reason = self._skip_reason(object_id, slots, selected)
            if reason:
                skipped.append({"name": name, "reason": reason, "count": len(items)})
                continue
            proposed = []
            for item in items:
                key = object_id, item.index
                try:
                    previous = receipts.previous(key, name)
                    starting_transform = _original_scale(item.transform, previous)
                    transformed = scale_transform(starting_transform, correction)
                except ProjectError as error:
                    reason = str(error)
                    break
                reason = self.geometry.check(
                    object_id,
                    printable_parts(obj),
                    transformed,
                    correction.contour_mm,
                    plate,
                    len(self.plates),
                    tool_index,
                )
                if reason:
                    break
                proposed.append(
                    {
                        "object_id": object_id,
                        "index": item.index,
                        "name": name,
                        "base": starting_transform,
                        "transform": transformed,
                        "current_scale": scale_values(item.transform),
                        "scale": scale_values(transformed),
                        "current_contour": self.contour(object_id),
                        "contour": correction.contour_mm,
                        "previous_key": receipt_entry_id(previous) if previous else None,
                    },
                )
            if reason:
                skipped.append({"name": name, "reason": reason, "count": len(items)})
            else:
                changes.extend(proposed)
        return ProjectPlan(changes, skipped)

    def _set_receipt(self, receipt_id: str) -> None:
        root = self.root
        for node in list(root.childNodes):
            if _is_receipt(node):
                root.removeChild(node)
        marker = self.model.createElement("metadata")
        marker.setAttribute("name", RECEIPT_MARKER)
        marker.appendChild(self.model.createTextNode(receipt_id))
        root.insertBefore(marker, self.model.getElementsByTagName("resources")[0])

    def write(
        self,
        target: Path,
        changes: list[dict[str, Any]],
        *,
        receipt_id: str | None = None,
    ) -> None:
        """Write a new project, invalidating cached slices and preserving geometry.

        Never edit the input path. Retain assembly translations and adjust its
        local scale by the same ratio as the corresponding build item.
        """
        if receipt_id is not None:
            self._set_receipt(receipt_id)
        previous = {(entry["object_id"], entry["index"]): entry for entry in changes}
        for key, entry in previous.items():
            self.nodes[key].setAttribute("transform", " ".join(map(str, entry["transform"])))
            obj = self.objects[key[0]]
            value = obj.find(f"metadata[@key='{CONTOUR}']")
            if value is None:
                value = ET.Element("metadata", key=CONTOUR)
                obj.insert(0, value)
            value.set("value", str(entry["contour"]))
        for node in self.settings.findall("assemble/assemble_item"):
            key = node.attrib["object_id"], int(node.attrib["instance_id"])
            if key not in previous:
                continue
            before = scale_values(self.instances[key].transform)
            after = scale_values(previous[key]["transform"])
            matrix = tuple(map(float, node.attrib["transform"].split()))
            node.set(
                "transform",
                " ".join(
                    str(value * after[i // 3] / before[i // 3] if i < 9 else value)
                    for i, value in enumerate(matrix)
                ),
            )
        for plate in self.settings.findall("plate"):
            for node in plate.findall("metadata[@key='gcode_file']"):
                plate.remove(node)
        replacements = {
            MODEL: self.model.toxml(encoding="UTF-8"),
            OBJECTS: ET.tostring(self.settings, encoding="UTF-8", xml_declaration=True),
            "Metadata/slice_info.config": b'<?xml version="1.0" encoding="UTF-8"?><config/>',
        }
        with ZipFile(self.path) as source, ZipFile(target, "x") as output:
            for entry in source.infolist():
                if (
                    entry.filename.endswith((".gcode", ".gcode.md5"))
                    or entry.filename == "Metadata/_rels/model_settings.config.rels"
                ):
                    continue
                data = replacements.get(entry.filename)
                output.writestr(entry, source.read(entry) if data is None else data)
