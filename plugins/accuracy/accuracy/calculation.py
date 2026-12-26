"""Reproduce the formulas in sheet «Расчёт» of the K3D v3.0 workbook.

Lengths are in millimetres, scale factors are dimensionless and a positive
contour correction grows each outer edge. Beam widths are measured across
the named beam and therefore belong to the other axis.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from math import fsum, isfinite
from typing import Any

from ..common.errors import CalibrationError


@dataclass(frozen=True)
class Dimension:
    """One workbook measurement and the way contour offset affects it."""

    code: str
    axis: str
    nominal_mm: float
    kind: str


DIMENSIONS = (
    Dimension("XWS", "y", 15, "width"),
    Dimension("XWL", "y", 15, "width"),
    Dimension("XLS", "x", 30, "depth"),
    Dimension("XLL", "x", 100, "depth"),
    Dimension("XLF", "x", 145, "overall"),
    Dimension("YWS", "x", 15, "width"),
    Dimension("YWL", "x", 15, "width"),
    Dimension("YLS", "y", 30, "depth"),
    Dimension("YLL", "y", 100, "depth"),
    Dimension("YLF", "y", 145, "overall"),
)


@dataclass(frozen=True)
class Correction:
    """Independent printer-axis scales and a signed contour offset in mm."""

    scale_x: float
    scale_y: float
    contour_mm: float

    def rounded_for_orca(self) -> "Correction":
        """Use two decimals in the scale percentages and three in the contour.

        Apply rounding only to the values intended for Orca. The workbook
        predictions retain full precision. Raise CalibrationError when a
        scale cannot be represented as a positive finite number at this precision.
        """
        if (
            not all(isfinite(value) for value in (self.scale_x, self.scale_y, self.contour_mm))
            or min(self.scale_x, self.scale_y) <= 0
        ):
            raise CalibrationError("error.correction_range")
        scale_places = Decimal("0.0001")
        contour_places = Decimal("0.001")
        try:
            rounded = Correction(
                float(Decimal(str(self.scale_x)).quantize(scale_places, rounding=ROUND_HALF_UP)),
                float(Decimal(str(self.scale_y)).quantize(scale_places, rounding=ROUND_HALF_UP)),
                float(
                    Decimal(str(self.contour_mm)).quantize(contour_places, rounding=ROUND_HALF_UP),
                )
                or 0.0,
            )
        except InvalidOperation as error:
            raise CalibrationError("error.correction_range") from error
        if min(rounded.scale_x, rounded.scale_y) <= 0:
            raise CalibrationError("error.correction_range")
        return rounded


def measurements(values: Mapping[str, Any]) -> dict[str, float]:
    """Parse all ten positive finite lengths, accepting a decimal comma."""
    parsed = {}
    for dimension in DIMENSIONS:
        value = values.get(dimension.code)
        try:
            number = float(str(value).strip().replace(",", "."))
        except (TypeError, ValueError):
            raise ValueError(dimension.code) from None
        if not isfinite(number) or number <= 0:
            raise ValueError(dimension.code)
        parsed[dimension.code] = number
    return parsed


def predict_dimensions(
    values: Mapping[str, float],
    correction: Correction,
    baseline_contour_mm: float,
) -> dict[str, float]:
    """Apply a correction in printer axes and require positive finite dimensions."""
    result = {}
    scale_by_axis = {"x": correction.scale_x, "y": correction.scale_y}
    contour_delta_mm = 2 * (correction.contour_mm - baseline_contour_mm)
    for item in DIMENSIONS:
        size_mm = values[item.code] * scale_by_axis[item.axis]
        if item.kind != "depth":
            size_mm += contour_delta_mm
        if not isfinite(size_mm) or size_mm <= 0:
            raise CalibrationError("error.correction_dimension", dimension=item.code)
        result[item.code] = size_mm
    return result


def correction_for_orca(
    correction: Correction,
    values: Mapping[str, float],
    baseline_contour_mm: float,
) -> Correction:
    """Validate the actual rounded settings against the first-print measurements."""
    rounded = correction.rounded_for_orca()
    predict_dimensions(values, rounded, baseline_contour_mm)
    return rounded


def _axis_scale(
    values: Mapping[str, float],
    axis: str,
    goal: str,
    use_contour: bool,
    baseline_contour_mm: float,
) -> float:
    dimensions = [
        item
        for item in DIMENSIONS
        if item.axis == axis and (not use_contour or item.kind == "depth")
    ]
    total = fsum(item.nominal_mm for item in dimensions)
    relative_weight = 1 / len(dimensions)
    weights = []
    for item in dimensions:
        absolute_weight = item.nominal_mm / total
        weights.append(
            {
                "absolute": absolute_weight,
                "relative": relative_weight,
                "balanced": (absolute_weight + relative_weight) / 2,
            }[goal],
        )
    references = [
        item.nominal_mm
        + (2 * baseline_contour_mm if not use_contour and item.kind != "depth" else 0)
        for item in dimensions
    ]
    if any(not isfinite(reference) or reference <= 0 for reference in references):
        raise CalibrationError("error.correction_range")
    try:
        mean_ratio = fsum(
            values[item.code] / reference * weight
            for item, reference, weight in zip(dimensions, references, weights, strict=True)
        )
    except OverflowError as error:
        raise CalibrationError("error.correction_range") from error
    if not isfinite(mean_ratio) or mean_ratio <= 0:
        raise CalibrationError("error.correction_range")
    scale = 1 / mean_ratio
    if not isfinite(scale):
        raise CalibrationError("error.correction_range")
    return scale


@dataclass(frozen=True)
class Calculation:
    correction: Correction
    predicted: dict[str, float]


def calculate(
    values: Mapping[str, float],
    goal: str,
    use_contour: bool,
    baseline_contour_mm: float = 0.0,
) -> Calculation:
    """Return the workbook correction and the ten theoretical dimensions.

    With the contour enabled, only depth measurements enter the scale fit.
    Their opposing offsets cancel. The six remaining measurements give the
    mean two-edge error after scaling, relative to the baseline contour.
    With contour disabled all measurements contribute to the scale fit and
    the output contour is exactly zero. For an existing Orca offset, fit to
    outer dimensions inflated by twice the old offset and then remove that
    offset in the prediction. Both modes match the workbook for a zero baseline.
    No intermediate results are rounded. Both the full-precision prediction
    and the settings rounded for Orca must produce positive finite dimensions.
    """
    values = measurements(values)
    if goal not in {"absolute", "relative", "balanced"}:
        raise ValueError("Unknown optimization goal")
    if not isfinite(baseline_contour_mm):
        raise CalibrationError("error.correction_range")
    scales = {}
    for axis in ("x", "y"):
        scales[axis] = _axis_scale(values, axis, goal, use_contour, baseline_contour_mm)

    contour_mm = 0.0
    if use_contour:
        outer = [item for item in DIMENSIONS if item.kind != "depth"]
        try:
            mean_edge_error_mm = fsum(
                values[item.code] * scales[item.axis] - item.nominal_mm for item in outer
            ) / (2 * len(outer))
        except OverflowError as error:
            raise CalibrationError("error.correction_range") from error
        contour_mm = baseline_contour_mm - mean_edge_error_mm
    correction = Correction(scales["x"], scales["y"], contour_mm)
    correction_for_orca(correction, values, baseline_contour_mm)
    return Calculation(correction, predict_dimensions(values, correction, baseline_contour_mm))
