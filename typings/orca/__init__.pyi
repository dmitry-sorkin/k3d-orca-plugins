from typing import TypeVar

from . import host as host
from . import pages as pages
from . import slicing as slicing

class base:  # noqa: N801 - name provided by the Orca API
    def register_capabilities(self) -> None: ...

_T = TypeVar("_T", bound=base)

def plugin(cls: type[_T]) -> type[_T]: ...
def register_capability(
    capability: type[pages.PagesPluginCapabilityBase | slicing.SlicingPipelineCapabilityBase],
) -> None: ...

class PluginResult:
    RecoverableError: PluginResult

class ExecutionResult:
    @staticmethod
    def failure(status: PluginResult, message: str, data: str = ...) -> ExecutionResult: ...
    @staticmethod
    def success(message: str = ...) -> ExecutionResult: ...

class LifecycleEvent:
    ObjectAdded: LifecycleEvent
    ObjectTransformed: LifecycleEvent
    PresetSelected: LifecycleEvent
    SliceStarted: LifecycleEvent
    GCodeExportStarted: LifecycleEvent
    GCodeExportFinished: LifecycleEvent
    SlicingJobComplete: LifecycleEvent
    ProjectClosed: LifecycleEvent
    NewProject: LifecycleEvent

class LifecycleEvtCode:
    Ok: LifecycleEvtCode
