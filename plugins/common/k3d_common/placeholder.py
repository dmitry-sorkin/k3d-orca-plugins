"""Build the placeholder model that marks the area a calibration prints on.

The plugin cannot add objects through the Orca API: the only way to put a model
on the plate is to open a model file, as the dimensional accuracy calibrator
does. The box covers the test footprint for collision checks and adaptive bed
meshing. Its height also affects height-dependent machine end G-code.

The model is written as a 3MF project rather than an STL, because only 3MF can
carry per-object settings: the ``extruder`` metadata is what makes Orca assign
the part to the chosen tool and preheat it in its own start G-code, matching the
``T<n>`` command the calibrator body prints with.
"""

from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>
  <Default Extension="config" ContentType="text/xml"/>
</Types>
"""

ROOT_RELS = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Target="/3D/3dmodel.model" Id="rel-1"
                Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>
</Relationships>
"""

MODEL_TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<model unit="millimeter" xml:lang="en-US"
       xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">
  <metadata name="Title">{title}</metadata>
  <resources>
    <object id="1" type="model" name="{name}">
      <mesh>
        <vertices>
{vertices}
        </vertices>
        <triangles>
{triangles}
        </triangles>
      </mesh>
    </object>
  </resources>
  <build>
    <item objectid="1" transform="1 0 0 0 1 0 0 0 1 0 0 0"/>
  </build>
</model>
"""

SETTINGS_TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<config>
  <object id="1">
    <metadata key="name" value="{name}"/>
    <metadata key="extruder" value="{extruder}"/>
    <part id="1" subtype="normal_part">
      <metadata key="name" value="{name}"/>
      <metadata key="extruder" value="{extruder}"/>
    </part>
  </object>
</config>
"""

PLACEHOLDER_HEIGHT_MM = 1.0
"""Default height for calibrations that do not supply a tower height."""

BOX_FACES = (
    ("000", "110", "100"),
    ("000", "010", "110"),  # bottom
    ("001", "101", "111"),
    ("001", "111", "011"),  # top
    ("000", "100", "101"),
    ("000", "101", "001"),  # front
    ("100", "110", "111"),
    ("100", "111", "101"),  # right
    ("110", "010", "011"),
    ("110", "011", "111"),  # back
    ("010", "000", "001"),
    ("010", "001", "011"),  # left
)
"""Twelve triangles of a closed box, wound outwards."""


def name_token(value: float) -> str:
    """Format a number for a model name without a dot or a minus sign.

    Orca builds the exported G-code name from the object name and treats the
    first dot as the start of a file extension, so "0.01" became "0" in the
    .gcode name. Writing the decimal separator as "p" keeps the precision both
    in the model name and in the exported file: 0.01 -> 0p01.
    """
    return f"{value:g}".replace(".", "p").replace("-", "m")


def box_triangles(
    min_x_mm: float,
    min_y_mm: float,
    max_x_mm: float,
    max_y_mm: float,
    height_mm: float = PLACEHOLDER_HEIGHT_MM,
    base_z_mm: float = 0.0,
) -> tuple[list[tuple[float, float, float]], list[tuple[int, int, int]]]:
    """Return the box vertices and triangles in printer coordinates."""
    x0, y0, x1, y1 = min_x_mm, min_y_mm, max_x_mm, max_y_mm
    z0, z1 = base_z_mm, base_z_mm + height_mm
    corners = {
        "000": (x0, y0, z0),
        "100": (x1, y0, z0),
        "110": (x1, y1, z0),
        "010": (x0, y1, z0),
        "001": (x0, y0, z1),
        "101": (x1, y0, z1),
        "111": (x1, y1, z1),
        "011": (x0, y1, z1),
    }
    order = [
        "000",
        "100",
        "110",
        "010",
        "001",
        "101",
        "111",
        "011",
    ]
    index = {key: position for position, key in enumerate(order)}
    vertices = [corners[key] for key in order]
    triangles = [(index[a], index[b], index[c]) for a, b, c in BOX_FACES]
    return vertices, triangles


def write_placeholder(
    storage: str | Path,
    name: str,
    footprint: tuple[float, float, float, float],
    extruder_slot: int = 1,
    height_mm: float = PLACEHOLDER_HEIGHT_MM,
) -> Path:
    """Write a 3MF placeholder carrying the object name and its extruder slot.

    ``name`` is used both as the file stem and as the object name, so the plate
    shows the calibration's own label. ``extruder_slot`` is one-based: Orca
    stores the filament slot that feeds the part, so a chosen tool T1 that is
    fed by the second filament slot gets ``2``.
    """
    min_x_mm, min_y_mm, max_x_mm, max_y_mm = footprint
    vertices, triangles = box_triangles(min_x_mm, min_y_mm, max_x_mm, max_y_mm, height_mm)
    vertex_text = "\n".join(
        f'          <vertex x="{x:.6f}" y="{y:.6f}" z="{z:.6f}"/>' for x, y, z in vertices
    )
    triangle_text = "\n".join(
        f'          <triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in triangles
    )
    model = MODEL_TEMPLATE.format(
        title=name,
        name=name,
        vertices=vertex_text,
        triangles=triangle_text,
    )
    settings = SETTINGS_TEMPLATE.format(name=name, extruder=max(1, extruder_slot))
    # The object name may already end with .3mf: that tail is a marker the
    # slicer trims from the export name, so the file keeps one extension.
    stem = name[:-4] if name.lower().endswith(".3mf") else name
    path = Path(storage) / f"{stem}.3mf"
    path.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", CONTENT_TYPES)
        archive.writestr("_rels/.rels", ROOT_RELS)
        archive.writestr("3D/3dmodel.model", model)
        archive.writestr("Metadata/model_settings.config", settings)
    return path
