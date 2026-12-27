# K3D Kalibrators OrcaSlicer Plugin

[Русский](README.ru.md)

**[Download the recommended version](https://github.com/dmitry-sorkin/k3d-orca-plugins/releases/latest)** · [Try a Nightly build](https://github.com/dmitry-sorkin/k3d-orca-plugins/releases/tag/nightly) (experimental)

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

## Installation and updates

Choose **Recommended** for everyday use. **Nightly** includes recent fixes from `main` and may have regressions. Use the same steps to install either version or switch back.

![OrcaSlicer plugin installation](./pics/orcaslicer_installation.png)

1. Follow a download link above. On the release page, download the **`.whl`** file. Older releases list it under **Assets**.
2. Open the OrcaSlicer menu.
3. Select **Plugins**.
4. Open the installation menu.
5. Choose **Install local plugin**, select the downloaded wheel and confirm replacement if prompted.
6. Enable the plugin.
7. Make sure **K3D Kalibrators** is last in the slicing pipeline.

Bookmark the Nightly page for new builds. It links to the latest wheel and up to 19 earlier ones. If a build stops working, install an earlier wheel and include the short commit hash from the nightly title in your report.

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
