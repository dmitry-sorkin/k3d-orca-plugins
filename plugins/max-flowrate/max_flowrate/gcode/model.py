"""Name the Max Flowrate placeholder; the builder itself is shared."""

MODEL_PREFIX = "k3d_max_flowrate"
"""Prefix of the placeholder file and object names."""


def model_name(start_flow_mm3_s: float, end_flow_mm3_s: float, flow_step_mm3_s: float) -> str:
    """Return the placeholder name for a flow test frame.

    The numbers are written without trailing zeros, so the plate shows
    ``k3d_max_flowrate_5-25_d2`` for the default range.
    """
    # Orca trims the exported name at its last dot, so real dots stay in the
    # name and a throwaway suffix after the final dot takes the cut instead.
    return (f"{MODEL_PREFIX}_{start_flow_mm3_s:g}-{end_flow_mm3_s:g}"
            f"_d{flow_step_mm3_s:g}.3mf")
