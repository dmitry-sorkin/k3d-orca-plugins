# Retraction implementation

The [verified K3D v1.8 Go source](https://github.com/dmitry-sorkin/k3d_rct/blob/d3984b54db54f630d38a0166197a838319a7ce58/main.go) is the reference for motion, geometry, and ordering.

## Tower placement and segments

[The domain planner](retraction/domain/calibration.py) uses two 15 mm square towers, two 30 mm zigzag rafts, and a purge in front of both rafts. It reuses the shared K3D zigzag and bed checks. The actual printable polygon supplies the coordinate system, including centered origins. The purge and both raft footprints must fit within printable limits and outside exclusions.

The raft occupies the first layer of the first segment. Segment height is rounded down to whole layers, with at least two layers per segment. Each sweep interpolates from the bottom to the top with its original direction and inclusive endpoints. A wider first layer distinguishes each later segment.

Each segment table row uses the same rounded distance, speed, and first wall Z consumed by the renderer. A zero retract length emits no E-only command in that segment. The web version clamps later segments to at least 0.1 mm even when its table reports zero.

## Travel and extrusion

The [renderer](retraction/gcode/renderer.py) preserves the K3D clockwise path, shifted right seam, inner-before-outer order. Normal mode alternates tower order. Hard mode starts every layer on the right. Short connectors of at most 0.8 mm retain print speed and carry no extrusion. The move between the inner and outer walls is a travel at any selected line width.

The extrusion formula is nominal line width times layer height times XY distance, divided by the circular filament cross section. Profile flow scales this deposition. The renderer sets `M221` to 100% so firmware does not also scale the explicit retract and recovery distances. Feedrates use mm/s in the plan and mm/min in G-code `F` words. Orca Preview receives layer and feature metadata.

## Profile settings and startup

The [Orca adapter](retraction/integration/orca_settings.py) reads layered profile values with overrides, including active line widths, retraction settings, and constant PA. One layer height applies to rafts and walls, following the web test. The speed sweep applies the same value to withdrawal and recovery.

The standalone renderer uses the machine start and end templates. The [template renderer](../common/k3d_common/templates.py) supports basic Orca references and `$LA` for the optional PA command. On multi-tool printers, the test selects the tool mapped to the chosen filament after startup and before its first move. RepRapFirmware's fixed PA adapter addresses `D0`.
