# K3D calibrator documentation

[Russian developer guide](README.md) · [Plugin installation](../README.en.md)

## Project layout

Each calibrator has its own source directory under plugins/. [Max Flowrate](../plugins/max-flowrate/max_flowrate) covers the path from Orca presets to a G-code file. [Pressure Advance](../plugins/pressure-advance/pressure_advance) adds tower planning, four test modes and result tables. [Retraction](../plugins/retraction/retraction) plans a two-tower sweep of retraction length and speed. [Dimensional Accuracy](../plugins/accuracy/accuracy) calculates corrections from K3D measurements, stores runs and creates 3MF project copies. The [K3D collection](../plugins/k3d-calibrators/k3d_calibrators) registers the pages and serves the catalog. [Shared modules](../plugins/common/k3d_common) provide the form and header, profile bindings, bed geometry, firmware commands and file opening in Orca.

For G-code calibrators, `orca_workspace` combines the printer, selected tool and form limits. A manual boundary or height can narrow the usable area, and the profile's keep-outs still apply. `MotionWriter` checks the rounded positions and collision-volume intersections before the job is saved. This covers moves generated for the test. Machine start and end G-code follow the printer profile.

The Pressure Advance and Retraction planners check an upper estimate for wall G-code lines before building paths. Above 100,000 estimated lines, the form asks the user to reduce the test size. The same limit applies when calculating a preview.

Dimensional Accuracy keeps workbook formulas, 3MF archive handling and WebView code separate. `export_3mf_copy()` captures the active project with unsaved overrides. Instance scales and object contour settings are written to the copy. The calculator checks the prediction from the K3D formula and the settings rounded for Orca. Saved results are checked again before application. Both **K3D Calibrators** and **K3D Accuracy** forward project events to `AccuracyNotifications`, which shows a single notification for the current set of discrepancies.

The wheel builder places component directories next to each other under the plugin's entry package. For example, plugins/max-flowrate/max_flowrate/ui/controller.py becomes k3d_calibrators.max_flowrate.ui.controller in the collection wheel. The standalone wheel embeds the same implementation under k3d_max_flowrate.max_flowrate. The API reference follows the collection's package layout and documents the standalone entry point as well.

## Build and update a local OrcaSlicer installation

Run from the project root on Windows.

~~~powershell
.\tools\build_and_install_orca.ps1
~~~

The command builds the collection wheel and installs it into k3d_calibrators under %APPDATA%\OrcaSlicer\orca_plugins. It backs up the previous wheel and, when OrcaSlicer is closed, the extracted cache. While OrcaSlicer is open, the existing page keeps its draft until you reload the plugin. When ready, right-click k3d-calibrators in the plugin manager and choose **Delete cache and reload**.

## Build the API reference

Run from orca-plugins on Windows with Python 3.11 or newer.

~~~powershell
python -m venv .venv-docs
.\.venv-docs\Scripts\python.exe -m pip install -r docs/requirements.txt
.\.venv-docs\Scripts\python.exe tools/build_docs.py
~~~

Open **build/api/index.html** from the repository root. pdoc renders signatures and English docstrings from both wheels and links between modules and classes. The build supplies a minimal Orca module to import the page classes offline. Documentation dependencies live in the virtual environment.

## Run the tests

~~~powershell
python -B -m unittest discover -s plugins/max-flowrate/tests -v
python -B -m unittest discover -s plugins/k3d-calibrators/tests -v
~~~

The tests load the wheel contents with a simulated Orca API. They cover planning, G-code, profile handling, page routing, translations and WebView packaging. Dimensional Accuracy tests check workbook parity, preserved placement in 3MF, applying a calculation before verification and the history actions. See the [calibrator conventions](../CALIBRATOR_CONVENTIONS.md) and implementation notes for [Max Flowrate](../plugins/max-flowrate/DEVELOPMENT.md) and [Pressure Advance](../plugins/pressure-advance/DEVELOPMENT.md).
