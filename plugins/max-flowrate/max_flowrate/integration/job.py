"""Choose the Max Flowrate job filename."""

from pathlib import Path

from ...common.jobs import save_job as save_calibration_job
from ..domain.calibration import Settings


def save_job(storage: str | Path, gcode: str, settings: Settings) -> Path:
    """Publish the job with a filename that contains its requested flow range."""
    prefix = f"K3D_MaxFlow_{settings.start_flow_mm3_s:g}-{settings.end_flow_mm3_s:g}"
    return save_calibration_job(storage, gcode, prefix)
