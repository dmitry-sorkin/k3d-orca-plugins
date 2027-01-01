"""Show the calibrated PA slice in a second, independent OrcaSlicer window."""

from ...common.calibration_preview import CalibrationPreview
from .controller import (
    AUTO_PREVIEW_FLAG,
    BODY_NAME,
    CATALOGS,
    SESSION,
    PressureAdvanceController,
)


class PressureAdvancePreview(CalibrationPreview):
    """Pair the worker's file event with the editor's slice completion across catalog tabs."""

    def __init__(self) -> None:
        super().__init__(
            auto_preview_flag=AUTO_PREVIEW_FLAG,
            body_name=BODY_NAME,
            placeholder_pattern="k3d_pa_*.3mf",
            preview_directory="pa-preview",
            preview_file_name="K3D-PA-PREVIEW-ONLY.gcode",
            log_label="PA",
            pipeline_ready=PressureAdvanceController.pipeline_ready,
            catalogs=CATALOGS,
            session=SESSION,
        )
