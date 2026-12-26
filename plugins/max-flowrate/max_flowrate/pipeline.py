"""Keep the registered pipeline class at its original import path."""

from ..common.pipeline import (
    BODY_NAMES,
    PENDING_NAME,
    CalibrationPipeline,
    find_pending_body,
    pending_path,
)

__all__ = [
    "BODY_NAMES",
    "PENDING_NAME",
    "MaxFlowratePipeline",
    "find_pending_body",
    "pending_path",
]


class MaxFlowratePipeline(CalibrationPipeline):
    """Stable Orca capability shared by the wizard calibrators."""
