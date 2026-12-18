# K3D Calibrators for OrcaSlicer

[Русский](README.md)

OrcaSlicer plugins based on the calibration methods from [K3D](https://k3d.tech/). The plugin adds a single **K3D Calibrators** tab. Currently only Max Flowrate is shown there; the other calibrators are bundled but hidden. A calibrator can also be reached through Orca's **Space** search.

| Calibrator | Features |
| --- | --- |
| [Max Flowrate](plugins/max-flowrate/README.en.md) | Generates a maximum volumetric flow test for Klipper, Marlin and RepRapFirmware. It reads effective Orca settings, shows where values came from and accepts manual overrides. |
| [Pressure Advance](plugins/pressure-advance/README.en.md) | Generates a Pressure Advance tower with optional smooth time, acceleration, or volumetric flow sweeps. |
| [Retraction](plugins/retraction/README.en.md) | Prints two towers to test retraction distance and speed in normal or hard mode. |
| [Dimensional accuracy](plugins/accuracy/README.en.md) | Calculates X/Y scales and outer contour compensation from K3D v8 measurements, saves verification runs and applies corrections to a project copy. |

## Installation

Building from source requires Python 3.11 or newer. Build the wheel from the repository root.

~~~powershell
python tools/build_wheel.py plugins/k3d-calibrators
~~~

The builder prints the path to the .whl in **build/wheels/k3d-calibrators/**. In OrcaSlicer 2.5.2, open **File → Plugins → Install local plugin**, select the wheel and enable **k3d-calibrators**. The plugin manager lets you enable individual tabs.

To share a test build, send the .whl file. To update your own installation from source, use the [build-and-install command](docs/README.en.md#build-and-update-a-local-orcaslicer-installation).

On Windows, Max Flowrate, Pressure Advance and Retraction open their G-code in Preview. Dimensional Accuracy adds an STL to an empty project and applies corrections through a 3MF copy. If automatic opening is unavailable, the plugin shows the saved file path.

## Repository layout

| Directory | Contents |
| --- | --- |
| [plugins/k3d-calibrators](plugins/k3d-calibrators) | Collection wheel, page registration and router |
| [plugins/max-flowrate](plugins/max-flowrate) | Max Flowrate sample planning, profile bindings and G-code renderer |
| [plugins/pressure-advance](plugins/pressure-advance) | Pressure Advance tower, face sweeps and segment reference table |
| [plugins/retraction](plugins/retraction) | Retraction towers and length/speed sweep table |
| [plugins/accuracy](plugins/accuracy) | Measurements, K3D v3.0 calculations, run history and 3MF compensation |
| [plugins/common](plugins/common) | Shared WebView form, profiles, translations, geometry, firmware commands and Preview |
| [docs](docs/README.en.md) | Package layout, tests and pdoc instructions |
| [tools](tools) | Wheel and API documentation builds |

[Conventions for adding a calibrator (Russian)](CALIBRATOR_CONVENTIONS.md)

## License and credits

The plugin is licensed under [GPL-3.0](LICENSE). Max Flowrate is based on the [K3D calibrator](https://k3d.tech/calibrations/max_flowrate/calibrator/) by Dmitry Sorkin, Kekht and YTKAB0BP. Pressure Advance is based on the [K3D v2.8 calibrator](https://k3d.tech/calibrations/la/calibrator/) by the same authors and alex1989. Retraction is a port of [k3d_rct](https://github.com/dmitry-sorkin/k3d_rct). [K3D website source](https://github.com/dmitry-sorkin/k3d-site)
