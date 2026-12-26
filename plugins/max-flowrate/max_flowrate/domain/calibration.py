"""Plan the K3D v0.7 volumetric-flow samples independently of Orca and G-code."""

from dataclasses import dataclass, replace
from decimal import Decimal
from math import ceil, pi, sqrt

from ...common.extrusion import Bead, filament_area_mm2
from ...common.motion import commanded_speed_mm_s
from .errors import CalibrationError
from .geometry import Bed, Rectangle


@dataclass(frozen=True)
class Settings:
    """Validated machine, material and test options for a single job.

    Distances and feedrates are in mm and mm/s. Temperature fields use
    degrees Celsius. Flow ranges are in mm³/s. Filament-per-sample and
    retract lengths measure raw filament travel at the extruder. Machine
    start and end code may contain supported temperature and tool tokens.
    Build these settings with the parameter schema to validate user input.
    """

    nozzle_diameter_mm: float
    filament_diameter_mm: float
    z_offset_mm: float
    nozzle_temperature_c: int
    bed_temperature_c: int
    chamber_temperature_c: int
    print_speed_mm_s: float
    travel_speed_mm_s: float
    start_flow_mm3_s: float
    end_flow_mm3_s: float
    flow_step_mm3_s: float
    filament_per_sample_mm: float
    retract_length_mm: float
    retract_speed_mm_s: float
    deretract_speed_mm_s: float
    relative_extrusion: bool
    firmware_retraction: bool
    acceleration_mm_s2: float
    firmware: str
    start_gcode: str
    end_gcode: str


@dataclass(frozen=True)
class Sample:
    """One flow step and its lane layout in printer coordinates.

    Each printed leg has the same length. The even lane count makes the
    last leg end at the same Y from which the sample started.
    """

    nominal_flow_mm3_s: float
    bead: Bead
    start_x_mm: float
    start_y_mm: float
    line_length_mm: float
    line_count: int

    @property
    def actual_flow_mm3_s(self) -> float:
        """Compute the commanded flow after feedrate rounding or width clamping."""
        return self.bead.area_mm2 * self.bead.speed_mm_s


@dataclass(frozen=True)
class OmittedSample:
    """One flow step that did not fit; its bead is still known for the table."""

    nominal_flow_mm3_s: float
    bead: Bead


@dataclass(frozen=True)
class Plan:
    """A placed test, shared by the sample table and the G-code renderer.

    The purge path lies in the same working rectangle. A positive
    omitted_count records a suffix of flow steps that did not fit.
    """

    area: Rectangle
    purge_bead: Bead
    purge_leg_mm: float
    samples: tuple[Sample, ...]
    omitted_count: int
    omitted: tuple[OmittedSample, ...] = ()

    def footprint(self) -> tuple[float, float, float, float]:
        """Return the XY box the purge path and all samples occupy.

        Include half a bead width on every side, exactly as the plan
        validates its fit, so a placeholder model covers the same area
        the test prints on.
        """
        purge_x_mm = self.area.min_x + BED_EDGE_MARGIN_MM
        purge_y_mm = self.area.min_y + BED_EDGE_MARGIN_MM
        purge_half_mm = self.purge_bead.width_mm / 2
        min_x_mm = purge_x_mm - purge_half_mm
        min_y_mm = purge_y_mm - purge_half_mm
        max_x_mm = purge_x_mm + self.purge_leg_mm + purge_half_mm
        max_y_mm = purge_y_mm + self.purge_bead.width_mm + purge_half_mm
        for sample in self.samples:
            half_mm = sample.bead.width_mm / 2
            min_x_mm = min(min_x_mm, sample.start_x_mm - half_mm)
            min_y_mm = min(min_y_mm, sample.start_y_mm - half_mm)
            max_x_mm = max(
                max_x_mm,
                sample.start_x_mm + (sample.line_count - 1) * sample.bead.width_mm + half_mm,
            )
            max_y_mm = max(max_y_mm, sample.start_y_mm + sample.line_length_mm + half_mm)
        return min_x_mm, min_y_mm, max_x_mm, max_y_mm


BED_EDGE_MARGIN_MM = 5.0
SAMPLE_START_Y_MM = 10.0
SAMPLE_SPACING_MM = 5.0
PURGE_FLOW_MM3_S = 5.0
PURGE_FILAMENT_MM = 50.0


def flow_steps(start_mm3_s: float, end_mm3_s: float, step_mm3_s: float) -> list[float]:
    """Build the inclusive ascending range of test flows in mm³/s.

    Decimal arithmetic keeps the endpoint and interval stable when the
    inputs contain fractions. The last interval may be shorter. The step
    must be positive, as enforced by the form schema.
    """
    lower, upper = sorted((Decimal(str(start_mm3_s)), Decimal(str(end_mm3_s))))
    step = Decimal(str(step_mm3_s))
    count = ceil((upper - lower) / step)
    return [float(lower + index * step) for index in range(count)] + [float(upper)]


def bead_at_flow(flow_mm3_s: float, speed_mm_s: float, nozzle_diameter_mm: float = 0.0) -> Bead:
    """Derive bead dimensions for the requested volumetric flow and XY speed.

    The preferred line is twice as wide as it is tall. Clamp the width
    to the nozzle diameter if needed, then recompute the speed. Use
    the precision of G1 F so narrow steps keep distinct feedrates.
    """
    height_mm = sqrt(flow_mm3_s / (speed_mm_s * (1 + pi / 4)))
    if height_mm * 2 >= nozzle_diameter_mm:
        return Bead(height_mm * 2, height_mm, commanded_speed_mm_s(speed_mm_s))
    bead = Bead(nozzle_diameter_mm, nozzle_diameter_mm / 2, speed_mm_s)
    sample_speed_mm_s = commanded_speed_mm_s(flow_mm3_s / bead.area_mm2)
    return Bead(bead.width_mm, bead.height_mm, sample_speed_mm_s)


def minimum_fitting_step(settings: Settings, bed: Bed) -> int | None:
    """Return the smallest whole-number flow step that fits every sample.

    The sample count falls as the step grows, so the search over integer steps
    is binary. A step larger than the whole range leaves only the two endpoints,
    which is the least any positive step can ask for.
    """
    lower, upper = sorted((settings.start_flow_mm3_s, settings.end_flow_mm3_s))
    span = Decimal(str(upper)) - Decimal(str(lower))
    start = max(1, ceil(Decimal(str(settings.flow_step_mm3_s))))
    high = max(start, ceil(span))

    def fits(step: int) -> bool:
        try:
            plan = make_plan(replace(settings, flow_step_mm3_s=float(step)), bed)
        except CalibrationError:
            return False
        return plan.omitted_count == 0

    if not fits(high):
        return None
    low = start
    while low < high:
        middle = (low + high) // 2
        if fits(middle):
            high = middle
        else:
            low = middle + 1
    return low


def make_plan(settings: Settings, bed: Bed) -> Plan:
    """Place the purge path followed by as many consecutive samples as fit.

    Convert the requested filament length to extruded volume, and divide
    it by the bead area to find the printed distance for each sample.
    Validate the footprint including half the bead width on every side.
    Return a partial plan when only the tail fails to fit. Raise
    CalibrationError when there is no usable sample or print height.
    """
    area = bed.working_area()
    purge_bead = bead_at_flow(PURGE_FLOW_MM3_S, settings.print_speed_mm_s)
    filament_area = filament_area_mm2(settings.filament_diameter_mm)
    purge_leg_mm = min(
        PURGE_FILAMENT_MM * filament_area / purge_bead.area_mm2 / 2,
        area.width_mm - 10,
    )
    flow_values = flow_steps(
        settings.start_flow_mm3_s,
        settings.end_flow_mm3_s,
        settings.flow_step_mm3_s,
    )
    samples: list[Sample] = []
    sample_x_mm = area.min_x + BED_EDGE_MARGIN_MM
    sample_y_mm = area.min_y + SAMPLE_START_Y_MM
    max_line_mm = area.depth_mm - SAMPLE_START_Y_MM - BED_EDGE_MARGIN_MM
    if max_line_mm <= 0 or purge_leg_mm <= 0 or purge_bead.height_mm + settings.z_offset_mm <= 0:
        raise CalibrationError("error.bed_or_z")
    purge_x_mm = area.min_x + BED_EDGE_MARGIN_MM
    purge_y_mm = area.min_y + BED_EDGE_MARGIN_MM
    purge_half_width_mm = purge_bead.width_mm / 2
    if purge_y_mm + purge_bead.width_mm + purge_half_width_mm >= sample_y_mm or not bed.contains(
        Rectangle(
            purge_x_mm - purge_half_width_mm,
            purge_y_mm - purge_half_width_mm,
            purge_x_mm + purge_leg_mm + purge_half_width_mm,
            purge_y_mm + purge_bead.width_mm + purge_half_width_mm,
        ),
    ):
        raise CalibrationError("error.bed_fit")
    omitted: list[OmittedSample] = []
    for index, nominal_flow_mm3_s in enumerate(flow_values):
        bead = bead_at_flow(
            nominal_flow_mm3_s,
            settings.print_speed_mm_s,
            settings.nozzle_diameter_mm,
        )
        if bead.speed_mm_s <= 0 or bead.height_mm + settings.z_offset_mm <= 0:
            raise CalibrationError("error.bed_or_z")
        full_length_mm = settings.filament_per_sample_mm * filament_area / bead.area_mm2
        # Each sample has an even number of lanes so its final Y equals its starting Y.
        line_count = 2 * ceil(full_length_mm / (2 * max_line_mm))
        line_length_mm = full_length_mm / line_count
        end_x_mm = sample_x_mm + (line_count - 1) * bead.width_mm
        half_width_mm = bead.width_mm / 2
        fits = end_x_mm + bead.width_mm <= area.max_x and bed.contains(
            Rectangle(
                sample_x_mm - half_width_mm,
                sample_y_mm - half_width_mm,
                end_x_mm + half_width_mm,
                sample_y_mm + line_length_mm + half_width_mm,
            ),
        )
        if not fits:
            omitted = [OmittedSample(nominal_flow_mm3_s, bead)]
            for remaining_flow_mm3_s in flow_values[index + 1 :]:
                omitted.append(
                    OmittedSample(
                        remaining_flow_mm3_s,
                        bead_at_flow(
                            remaining_flow_mm3_s,
                            settings.print_speed_mm_s,
                            settings.nozzle_diameter_mm,
                        ),
                    ),
                )
            break
        sample = Sample(
            nominal_flow_mm3_s,
            bead,
            sample_x_mm,
            sample_y_mm,
            line_length_mm,
            line_count,
        )
        # The sample table and G-code mapping show flow to three decimals.
        # An extra endpoint with the same displayed flow cannot guide calibration.
        if samples and round(sample.actual_flow_mm3_s, 3) <= round(
            samples[-1].actual_flow_mm3_s,
            3,
        ):
            raise CalibrationError("error.flow_resolution", "flow_step_mm3_s")
        samples.append(sample)
        sample_x_mm = end_x_mm + SAMPLE_SPACING_MM
    if not samples:
        raise CalibrationError("error.bed_fit")
    return Plan(area, purge_bead, purge_leg_mm, tuple(samples), len(omitted), tuple(omitted))
