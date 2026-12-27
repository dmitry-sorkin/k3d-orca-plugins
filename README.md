# K3D Kalibrators OrcaSlicer Plugin

[Русский](README.ru.md)

An OrcaSlicer plugin containing calibrations based on [K3D](https://k3d.tech/) methods.

Currently available:

| Name | Description |
| :--- | :--- |
| [Maximum volumetric flow](https://k3d.tech/calibrations/max_flowrate/) | Generates calibration G-code for maximum volumetric flow calibration for the current printer and filament combination. The method is accurate and repeatable, and also prepares data for calibrating under-extrusion at high flow rates with Flowpensator |
| [Pressure Advance](https://k3d.tech/calibrations/la/) | Tests Pressure Advance in isolation from Input Shaping; supports calibrating the PA smoothing time and adaptive PA in a single print |

Planned:

| Name | Description |
| :--- | :--- |
| [Retractions](https://k3d.tech/calibrations/retractions/) | A retraction test as close to real printing as possible, with many settings |
| [Accuracy](https://k3d.tech/calibrations/accuracy/) | A simple and fast calibration that can significantly improve print accuracy |
| ??? | There are a few more calibrations it would be nice to implement in the plugin. But which ones — that's still a secret ;-) |

## Installation

![OrcaSlicer plugin installation](./pics/orcaslicer_installation.png)

1. Download the plugin from the [releases page](../../releases);
2. Open the menu;
3. Select `Plugins`;
4. In the window that opens, open the installation menu;
5. Select `Install local plugin` and choose the previously downloaded file;
6. Activate the plugin;
7. Add `K3D Kalibrators` to the end of the slicing pipeline.

For Bambu Lab, [verify the Pressure Advance tower](plugins/pressure-advance/DEVELOPMENT.md#verify-a-sliced-plate) in Preview and check the exported plate before printing.

## Building from source

Install [uv](https://docs.astral.sh/uv/) and run these commands from the repository root.

~~~sh
uv sync --locked --python 3.11
uv run --frozen python tools/build_wheel.py plugins/k3d-kalibrators
~~~

The installable wheel is in `build/wheels/k3d-kalibrators/`. Development uses Python 3.11 or newer. The plugin works with Orca's Python 3.10 and has no external runtime dependencies.

See [Development](DEVELOPMENT.md) for tests, code checks, local hooks and release verification.

## License and credits

The plugin is distributed under [GPL-3.0](LICENSE).

Many thanks to:

- Kekht, YTKAB0BP and alex1989 for help creating the original calibrators on which this plugin is based;
- maeln0r for creating the original version of the calibrator.
