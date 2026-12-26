"""Expose Pressure Advance as a dedicated Orca Pages capability."""

from ...common.page import CalibrationPage
from .controller import PressureAdvanceController


class PressureAdvancePage(CalibrationPage):
    name = "K3D Pressure Advance"
    controller_type = PressureAdvanceController
