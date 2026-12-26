from . import ExecutionResult

class Step:
    psGCodePostProcess: Step  # noqa: N815 - name provided by the Orca API

class SlicingPipelineContext:
    step: Step
    gcode_path: str

class SlicingPipelineCapabilityBase:
    def get_name(self) -> str: ...
    def execute(self, ctx: SlicingPipelineContext) -> ExecutionResult: ...
