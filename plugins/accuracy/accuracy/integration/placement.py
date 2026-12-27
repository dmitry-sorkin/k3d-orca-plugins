"""Validate the compensated body of each instance in an Orca project."""

from math import ceil, inf, isfinite, sqrt
from pathlib import Path
from typing import Any
from xml.dom.minidom import Element
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from ...common.errors import CalibrationError
from ...common.forms import polygon
from ...common.geometry import Bed, Rectangle, bounds, touches_rectangle
from ...common.orca_workspace import workspace_from_config
from ...common.profiles import nullable_number_at, points_from_config

IDENTITY = (1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0)
Point3 = tuple[float, float, float]


def transform_point(transform: tuple[float, ...], vertex: Point3) -> Point3:
    """Apply the 3MF affine matrix, with its translation in the last three words."""
    x, y, z = vertex

    def coordinate(i: int) -> float:
        return transform[i] * x + transform[i + 3] * y + transform[i + 6] * z + transform[i + 9]

    return coordinate(0), coordinate(1), coordinate(2)


class PrintGeometry:
    """Lazily resolve native Orca meshes and check their transformed print bounds.

    The XY rectangle encloses each printable part, with padding for positive
    contour compensation. This is conservative around notches and keep-outs.
    Orca lays out multiple beds in a square grid with a gap of 20% of bed size.
    """

    def __init__(self, path: Path, resources: Element, config: dict[str, Any]) -> None:
        self.path = path
        self.resources = {
            node.getAttribute("id"): node for node in resources.getElementsByTagName("object")
        }
        self.config = config
        self.meshes: dict[tuple[str, str], tuple[Point3, ...]] = {}
        self.part_geometry: dict[str, tuple[tuple[Point3, ...], ...]] = {}

    def _vertices(self, archive: ZipFile, file: str, object_id: str) -> tuple[Point3, ...]:
        key = file, object_id
        if key not in self.meshes:
            if file:
                root = ET.fromstring(archive.read(file))  # noqa: S314 - parse the XML of an Orca-generated project copy
                mesh = root.find(f"./{{*}}resources/{{*}}object[@id='{int(object_id)}']/{{*}}mesh")
                if mesh is None:
                    raise ValueError("Missing 3MF component mesh")
                vertices = (
                    (
                        float(vertex.attrib["x"]),
                        float(vertex.attrib["y"]),
                        float(vertex.attrib["z"]),
                    )
                    for vertex in mesh.findall("./{*}vertices/{*}vertex")
                )
            else:
                vertices = (
                    (
                        float(vertex.getAttribute("x")),
                        float(vertex.getAttribute("y")),
                        float(vertex.getAttribute("z")),
                    )
                    for vertex in self.resources[object_id].getElementsByTagName("vertex")
                )
            self.meshes[key] = tuple(vertices)
        return self.meshes[key]

    def _parts(
        self,
        object_id: str,
        printable_parts: list[ET.Element],
    ) -> tuple[tuple[Point3, ...], ...]:
        if object_id in self.part_geometry:
            return self.part_geometry[object_id]
        native_object = self.resources[object_id]
        components = native_object.getElementsByTagName("component")
        part_ids = {part.attrib["id"] for part in printable_parts}
        with ZipFile(self.path) as archive:
            if components:
                meshes = []
                for component in components:
                    part_id = component.getAttribute("objectid")
                    if part_id not in part_ids:
                        continue
                    source = component.getAttribute("p:path").lstrip("/")
                    matrix = (
                        tuple(map(float, component.getAttribute("transform").split())) or IDENTITY
                    )
                    vertices = self._vertices(archive, source, part_id)
                    meshes.append(
                        vertices
                        if matrix == IDENTITY
                        else tuple(transform_point(matrix, vertex) for vertex in vertices),
                    )
                if not meshes:
                    raise ValueError("Missing printable components")
            else:
                meshes = [self._vertices(archive, "", object_id)]
        if not all(meshes):
            raise ValueError("Empty printable mesh")
        self.part_geometry[object_id] = tuple(meshes)
        return self.part_geometry[object_id]

    def check(
        self,
        object_id: str,
        parts: list[ET.Element],
        transform: tuple[float, ...],
        contour_mm: float,
        plate: int,
        plate_count: int,
        tool_index: int,
    ) -> str | None:
        """Return a skip reason for a model outside the workspace or unreadable geometry."""
        try:
            bed_polygon = polygon(points_from_config(self.config["printable_area"]))
            excluded = points_from_config(self.config.get("bed_exclude_area"))
            bed = Bed(
                bed_polygon,
                (polygon(excluded, minimum_area_mm2=0, allow_compound=True),)
                if len(excluded) >= 3
                else (),
            )
            configured_heights = (
                nullable_number_at(self.config.get("printable_height"), 0),
                nullable_number_at(self.config.get("extruder_printable_height"), tool_index),
            )
            maximum_z_mm = min(
                (z for z in configured_heights if z and isfinite(z) and z > 0),
                default=inf,
            )
            workspace = workspace_from_config(bed, maximum_z_mm, self.config, tool_index)
            plate_bounds = bounds(bed_polygon, 0)
            row, col = divmod(plate, ceil(sqrt(max(1, plate_count))))
            plate_x = col * int(plate_bounds.width_mm) * 1.2
            plate_y = -row * int(plate_bounds.depth_mm) * 1.2
            padding = max(0.0, contour_mm)
            for vertices in self._parts(object_id, parts):
                min_x = min_y = low = inf
                max_x = max_y = high = -inf
                for vertex in vertices:
                    x, y, z = transform_point(transform, vertex)
                    if not (isfinite(x) and isfinite(y) and isfinite(z)):
                        return "geometry"
                    min_x, min_y, low = min(min_x, x), min(min_y, y), min(low, z)
                    max_x, max_y, high = max(max_x, x), max(max_y, y), max(high, z)
                rectangle = Rectangle(
                    min_x - plate_x - padding,
                    min_y - plate_y - padding,
                    max_x - plate_x + padding,
                    max_y - plate_y + padding,
                )
                # A part may intentionally intersect the bed. Only its printed height matters.
                if high > maximum_z_mm + 1e-6 or not workspace.bed.contains(rectangle):
                    return "workspace"
                if any(
                    low <= region.maximum_z_mm
                    and high >= region.minimum_z_mm
                    and touches_rectangle(region.polygon_mm, rectangle)
                    for region in workspace.collision_volumes
                ):
                    return "workspace"
        except (
            CalibrationError,
            ET.ParseError,
            IndexError,
            KeyError,
            TypeError,
            ValueError,
            OverflowError,
        ):
            return "geometry"
        return None
