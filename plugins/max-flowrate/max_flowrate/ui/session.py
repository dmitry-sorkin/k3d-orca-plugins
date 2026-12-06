"""Share one Max Flowrate draft across the dedicated tab and the catalog."""

from ...common.session import CalibrationSession
from ..parameters import FIELDS


class MaxFlowrateSession(CalibrationSession):
    """Use Max Flowrate's field IDs for draft synchronization."""

    def __init__(self) -> None:
        super().__init__(FIELDS)


SESSION = MaxFlowrateSession()
"""Shared by the dedicated capability and the embedded catalog route."""
