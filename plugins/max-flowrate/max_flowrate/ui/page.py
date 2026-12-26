"""Expose Max Flowrate as a dedicated Orca Pages capability."""

from ...common.page import CalibrationPage
from .controller import MaxFlowrateController


class MaxFlowratePage(CalibrationPage):
    name = "K3D Max Flowrate"
    controller_type = MaxFlowrateController
