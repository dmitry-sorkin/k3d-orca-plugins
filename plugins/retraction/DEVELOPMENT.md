# Retraction implementation

The [verified K3D v1.8 Go source](https://github.com/dmitry-sorkin/k3d_rct/blob/d3984b54db54f630d38a0166197a838319a7ce58/main.go) is the reference for motion, geometry, and ordering.

## Tower placement and segments

[The domain planner](retraction/domain/calibration.py) uses two square towers, two square zigzag rafts, and a purge in front of both rafts. Tower and raft sides default to 15 and 30 mm and are editable in developer mode. It reuses the shared K3D zigzag and bed checks. The actual printable polygon supplies the coordinate system, including centered origins. The purge and both raft footprints must fit within printable limits and outside exclusions.

The raft occupies the first layer of the first segment. Segment height is rounded down to whole layers, with at least two layers per segment. Each sweep interpolates from the bottom to the top with its original direction and inclusive endpoints. A wider first layer distinguishes each later segment.

The segment count is derived from the two step fields. For each range whose endpoints differ, the planner computes `ceil(|top - bottom| / step) + 1`: values advance from the bottom by exactly the entered step, and if the step does not land on the top value, one final segment uses that top value. An unchanged range ignores its step and repeats its value. If both ranges change, their segment counts must match; a mismatch, more than 100 segments, or two unchanged ranges is rejected with a localized error.

Each segment table row uses the same rounded distance, speed, and first wall Z consumed by the renderer. A zero retract length emits no E-only command in that segment. The web version clamps later segments to at least 0.1 mm even when its table reports zero.

The result table is displayed top-to-bottom from the highest segment to segment 1, matching the printed tower. G-code generation and the reported segment numbers still run bottom-to-top.

## Travel and extrusion

The [renderer](retraction/gcode/renderer.py) preserves the K3D clockwise path, shifted right seam, inner-before-outer order. Normal mode alternates tower order. Hard mode starts every layer on the right. Short connectors of at most 0.8 mm retain print speed and carry no extrusion. The move between the inner and outer walls is a travel at any selected line width.

The extrusion formula is nominal line width times layer height times XY distance, divided by the circular filament cross section. Profile flow scales this deposition. The renderer sets `M221` to 100% so firmware does not also scale the explicit retract and recovery distances. Feedrates use mm/s in the plan and mm/min in G-code `F` words. Orca Preview receives layer and feature metadata.

## Wizard and slicing pipeline

The page uses the same three-step wizard as Pressure Advance. The sweep is entered as paired bottom and top rows for retraction length and speed, followed by the retraction length step, retraction speed step, tower spacing and hard mode. Advanced layer widths, tower and raft widths, segment height, speeds, acceleration and the optional fixed PA override appear in developer mode. Temperature, fan, flow and firmware values stay profile-backed.

[The controller](retraction/ui/controller.py) extends `WizardController`. It writes a `k3d_rct_<lengths>mm_<speeds>mms_x<segments>.3mf` placeholder whose footprint encloses both rafts and the purge, then arms `retraction_body.gcode` for the next sliced export. The placeholder height is the tower height, rounded up to the process layer height when Orca exposes both layer heights. [The shared pipeline](../common/k3d_common/pipeline.py) splices the body between Orca's expanded start and end G-code. The optional auto-preview has its own `retraction_auto_preview.enabled` flag and only matches retraction placeholders.

When both the retraction length and speed ranges change, the settings step shows a non-blocking yellow warning recommending separate calibrations. The warning is reported through the normal preview/result warning list, but it does not require confirmation before preparation.

## Value sources

### Profile-backed fields

| Retraction field | Orca profile value | Default when the profile value is absent |
| --- | --- | --- |
| `firmware` | `gcode_flavor`, mapped to `marlin`, `klipper` or `rrf` | Required |
| `bed_polygon` | `printable_area` | Required |
| `bed_exclusions` | `bed_exclude_area` | Empty |
| `printable_height_mm` | Smallest positive value of `printable_height` and `extruder_printable_height` for the selected tool | `0` (unknown) |
| `z_offset_mm` | `z_offset` | `0` |
| `travel_speed_mm_s` | `travel_speed` for the selected tool | `150` |
| `relative_extrusion` | `use_relative_e_distances` | `false` |
| `filament_diameter_mm` | `filament_diameter` for the selected filament | `1.75` |
| `nozzle_temperature_c` | `nozzle_temperature_initial_layer`, then `nozzle_temperature` for the selected filament | Required; expands standalone start templates only |
| `bed_temperature_c` | `<plate>_temp_initial_layer`, then `<plate>_temp` for the selected filament, where `<plate>` comes from the selected Orca plate type | Required; expands standalone start templates only |
| `chamber_temperature_c` | `chamber_temperature` for the selected filament | `0`; expands standalone start templates only |
| `fan_percent` | `fan_max_speed` for the selected filament, rounded to an integer | `100` |
| `flow_percent` | `filament_flow_ratio` for the selected filament, multiplied by 100 and rounded to four decimals | `100` |
| `apply_pressure_advance` | `enable_pressure_advance` for the selected filament | `false` |
| `pressure_advance` | `pressure_advance` for the selected filament when the flag above is true | `0` |
| `retract_length_bottom_mm` | `filament_retraction_length` for the selected filament, then `retraction_length` for the selected tool | `1.0` |
| `retract_speed_bottom_mm_s`, `retract_speed_top_mm_s` | `filament_retraction_speed` for the selected filament, then `retraction_speed` for the selected tool; the same value sets both endpoints | `30` for each endpoint |
| `layer_height_mm` | Positive `layer_height` | `0.25` |
| `outer_wall_line_width_mm` | Positive `outer_wall_line_width`, then `line_width`; percentage values use the selected nozzle diameter | `0.4`; falls back to the nozzle diameter when no positive width exists |
| `first_layer_line_width_mm` | Positive `initial_layer_line_width`, then `line_width`; percentage values use the selected nozzle diameter | `0.6`; falls back to the nozzle diameter when no positive width exists |
| `print_speed_mm_s` | Positive `outer_wall_speed`, then `inner_wall_speed` | `60` |
| `first_layer_speed_mm_s` | Positive `initial_layer_speed` | `30` |
| `acceleration_mm_s2` | Positive `outer_wall_acceleration` (a percentage resolves against `default_acceleration`), then `default_acceleration` | `0` (leave acceleration unchanged) |
| `start_gcode`, `end_gcode` | `machine_start_gcode`, `machine_end_gcode` | Required; used by the standalone renderer, not by the sliced body |

### Additional profile inputs

- `nozzle_diameter` provides the base for percentage line widths and the final width fallback.
- The active plate's filament map (with the project-wide `filament_map` as fallback), the preset filament names and the tool/nozzle vectors select the physical tool, label the filament and determine the tool count used in header commands.
- Raw `initial_layer_print_height` and `layer_height` are used only to round the placeholder height up to a complete process layer. They do not override the rounded `layer_height_mm` field.
- `extruder_printable_area`, `extruder_offset`, `bed_exclude_volumes`, `bed_exclude_volume_mode`, `extruder_bed_exclude_volumes` and `master_extruder_id` constrain the workspace and collision checks.
- `slicing_pipeline_plugin` is checked before preparation but is not a calibration value.

### Hardcoded test defaults

These are editable initial values stored in [the field schema](retraction/parameters.py), not values read from a profile:

- `retract_length_top_mm`: `0.2` mm. This is the initial upper endpoint of the sweep, not a constant length at every height. [The planner](retraction/domain/calibration.py) interpolates the retraction length and speed from the bottom endpoint to the top endpoint; every segment uses its resulting value and Z. With the default ten segments, the profile-derived bottom length (1.0 mm if absent) sweeps to the 0.2 mm top endpoint in equal steps.
- `retract_length_step_mm`: `0.1` mm. With the default 1.0 to 0.2 mm range this produces nine segments.
- `retract_speed_step_mm_s`: `5` mm/s.
- `segment_height_mm`: `3` mm; shown in developer mode only.
- `tower_spacing_mm`: `100` mm.
- `tower_width_mm`: `15` mm; shown in developer mode only.
- `raft_width_mm`: `30` mm; shown in developer mode only.
- `hard_mode`: `false`.

### Hardcoded geometry and motion constants

- Two towers on two rafts. Tower and raft footprints are square, with sides `tower_width_mm` and `raft_width_mm`. The rafts occupy the first layer of the bottom segment.
- Tower width must exceed `2.3 * outer_wall_line_width_mm`. Raft width must be at least `tower_width_mm + outer_wall_line_width_mm`, and the first-layer zigzag must fit at least three points per edge. Tower spacing must be at least the raft width. Invalid combinations name the corresponding field.
- The purge lies `PURGE_GAP_MM = 10` mm in front of the raft edge and spans between the outer raft edges. Its width is the first-layer line width.
- The raft zigzag side is `raft_width_mm - first_layer_line_width_mm`.
- Inner and outer wall sizes are `tower_width_mm - 2.3 * width` and `tower_width_mm - 0.5 * width`. Boundary-marking perimeters add `width / 2` to the tower width before the same offsets.
- Segment height is rounded down to whole layers; fewer than two layers per segment is rejected.
- Length and speed interpolation rounds each segment to `0.001` mm and `0.001` mm/s.
- First Z move speed is `7.5` mm/s; later layer Z moves use `5.0` mm/s.
- Connectors of `0.8` mm or less (`MIN_PRINT_MOVE_MM`) move without extrusion.
- Fan PWM is based on `255`; the first layer uses one third of the configured fan, then the first three wall layers ramp to the configured value.
- The placeholder model name is `k3d_rct_<bottom>-<top>mm_<bottom_speed>-<top_speed>mms_x<segments>.3mf`.

## Profile settings and startup

The [Orca adapter](retraction/integration/orca_settings.py) reads layered profile values with overrides, including active line widths, retraction settings, and constant PA. One layer height applies to rafts and walls, following the web test. The speed sweep applies the same value to withdrawal and recovery.

[`render_body`](retraction/gcode/renderer.py) omits the machine start and end templates for slicing. The standalone [`generate_gcode`](retraction/gcode/renderer.py) keeps them for callers that need a complete file. The [template renderer](../common/k3d_common/templates.py) supports basic Orca references and `$LA` for the optional PA command. On multi-tool printers, the test selects the tool mapped to the chosen filament after startup and before its first move; that mapping comes from the active plate and falls back to the project-wide `filament_map`. The prepared body records the one-based filament slot; at splice time the shared slicer resolves the `T` command from the final `filament_map` written by Orca, because Orca can remap tools during slicing. RepRapFirmware's fixed PA adapter addresses `D0`.
