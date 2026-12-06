# K3D Dimensional Accuracy

[Русский](README.md)

1. Open **K3D Accuracy** and add the K3D v8 model to an empty project. Use your normal print settings, assign a filament to the model and paint the seam in the notch shown in the diagram.
2. Click **Save first-print setup** before slicing. The plugin captures a 3MF with the effective profiles, overrides and painted seam. Slice and print normally in Orca.
3. Measure the cooled test piece as shown in the diagram and fill in the **Before** column. Select the optimization goal and calculate the corrections. **Set contour offset to zero** sets a final offset of 0 mm and fits scale using all measurements. The colors for measurements and predictions use the K3D workbook's deviation thresholds.
4. The calculated run is immediately available in the history. Optionally open the verification copy **as a project**, print it, fill in **After** and click **Save verification measurements**. Apply corrections or copy the result for the filament notes as soon as the calculation is complete.

Dimensions and scale percentages are shown to two decimal places, and the XY contour is shown to three. The hint under **Orca XY contour** shows the baseline offset and the K3D workbook adjustment. The plugin adds them before rounding the final value. The 3MF stores the rounded corrections. Predictions retain full calculation precision.

All predicted dimensions must remain positive before and after rounding the Orca settings. If an older run contains an invalid correction, open it and recalculate with corrected measurements.

**Start over** resets the current form. **Delete run** removes the selected history entry after confirmation. Saved 3MF projects remain available at their original paths.

## Applying corrections to parts

Pick a calculated or verified run and choose **Apply corrections to the current print**. Review the target scales and contour, then confirm the copy. If Orca asks how to open the file, choose **Open as project**. If automatic opening is unavailable, use the path shown with **File → Open Project**.

Scaling is relative to each part’s original scale. Outer contour compensation is applied as an object setting. A marker in the 3MF links the copy to the local record of original scales, including after Save As. If that record is missing, use the original project. Copies that predate the marker are recognized by their original path.

The preview checks the corrected bounds of the printable parts against the plate and tool workspace. Positive contour compensation expands the XY bounds. The rectangular bounds can exclude a part near a cutout or keep-out when its bounding rectangle crosses the edge. The preview also explains when an object is skipped for mixed materials, copies on different plates, or a rotation that would introduce shear.

Keep either **K3D Calibrators** or **K3D Accuracy** enabled for notifications. On project open, preset changes and model edits, the plugin finds the latest run with applied corrections or saved verification measurements for the same printer, filament, nozzle and tool. It checks printable instances across the project and skips the K3D test model and multi-material objects.

In a copy produced by the plugin, the check uses the scales in printer XY and the saved contour for each instance. A 90° rotation can swap different X and Y corrections and trigger a warning. A Z-only scale change does not trigger it. A printable part's filament override takes precedence over the object setting.

In a regular project, a warning appears when the contour differs or both XY axes are still at 100% despite a scaling correction. The notification appears once for the current set of discrepancies. Re-slicing alone does not trigger it. It uses the accuracy calculator's language setting and follows Orca's UI language in automatic mode when available. Paste the filament note manually.

## Code and sources

- `calculation.py` implements the K3D v3.0 computations with and without contour compensation, independently of Orca.
- `integration/` works with 3MF copies, calibration records and the saved corrections.
- `ui/` contains the Orca adapter, separate HTML, CSS and JavaScript, and the JSON translations. Both entry points use the same view.

The ten dimensions and measurement diagram come from the K3D v3.0 workbook. The v8 STL and seam illustration come from the K3D website sources. A STEP version is available with the original files. [K3D method and original files](https://k3d.tech/calibrations/accuracy/), [K3D source repository](https://github.com/dmitry-sorkin/k3d-site)
