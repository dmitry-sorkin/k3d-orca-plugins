"""Expose Retraction as a dedicated Orca Pages capability."""

from ...common.page import CalibrationPage
from .controller import RetractionController


class RetractionPage(CalibrationPage):
    name = "K3D Retraction"
    controller_type = RetractionController
