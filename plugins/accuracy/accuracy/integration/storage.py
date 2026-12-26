"""Store accuracy runs and their project artifacts in private plugin storage."""

import json
from pathlib import Path
from typing import Any
from uuid import uuid4

from ...common.errors import CalibrationError
from ..calculation import Correction, correction_for_orca, measurements


def saved_correction(run: dict[str, Any]) -> Correction:
    """Recheck a stored result before offering or applying its Orca settings.

    Older builds could save corrections that collapse a measured dimension.
    Keep the run available so its measurements can be edited and recalculated.
    """
    if not run["correction"]:
        raise CalibrationError("error.calculate")
    try:
        raw = Correction(**run["correction"])
        before = measurements(run["before"])
        return correction_for_orca(raw, before, run["baseline_contour"])
    except CalibrationError:
        raise
    except (KeyError, TypeError, ValueError, OverflowError) as error:
        raise CalibrationError("error.correction_range") from error


class AccuracyStorage:
    """Own independent versioned runs and project receipts.

    Keys originate in the plug-in or from a validated UI selection. Writes
    are staged alongside the destination so a failed write preserves the
    prior record. Project paths saved in a run are stored as relative names.
    """

    def __init__(self, storage: str | Path) -> None:
        self.root = Path(storage) / "accuracy-v1"
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, key: str, suffix: str) -> Path:
        """Return a path for a generated record or artifact inside storage."""
        if (
            not isinstance(key, str)
            or len(key) != 32
            or any(c not in "0123456789abcdef" for c in key)
        ):
            raise ValueError("Invalid accuracy record identifier")
        return self.root / f"{key}{suffix}"

    def write(self, path: Path, value: dict[str, Any]) -> None:
        """Atomically replace a UTF-8 JSON record, without writing partial data."""
        temporary = path.with_name(f".{uuid4().hex}.tmp")
        try:
            temporary.write_text(
                json.dumps(value, ensure_ascii=False, allow_nan=False),
                encoding="utf-8",
            )
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)

    def run(self, key: str) -> dict[str, Any]:
        """Read a run or raise if the requested record has disappeared."""
        return json.loads(self.path(key, ".run.json").read_text(encoding="utf-8"))

    def save_run(self, run: dict[str, Any]) -> None:
        """Persist the current phase, measurements and settings for a run."""
        self.write(self.path(run["id"], ".run.json"), run)

    def delete_run(self, key: str) -> None:
        """Remove one history record while retaining its project and repair files.

        An exported 3MF may still be open in Orca. The history entry is the
        only thing removed, and existing project receipts remain usable.
        """
        self.path(key, ".run.json").unlink(missing_ok=True)

    def runs(self) -> list[dict[str, Any]]:
        """Read saved runs newest first, ignoring unreadable records."""
        runs = []
        for path in self.root.glob("*.run.json"):
            try:
                runs.append(self.run(path.name.split(".", 1)[0]))
            except (OSError, ValueError):  # noqa: PERF203 - skip individual unreadable history files
                continue
        return sorted(runs, key=lambda run: run["created"], reverse=True)

    def receipt(self, project_path: str, receipt_id: str | None = None) -> dict[str, Any] | None:
        """Find a receipt by embedded ID or by the exact path of a legacy copy."""
        path = Path(project_path)
        prefix = "K3D-Accuracy-Applied-"
        if receipt_id is None:
            if not path.stem.startswith(prefix):
                return None
            receipt_id = path.stem.removeprefix(prefix)
            require_path = True
        else:
            require_path = False
        try:
            receipt = json.loads(self.path(receipt_id, ".receipt.json").read_text(encoding="utf-8"))
            return receipt if not require_path or Path(receipt["path"]) == path else None
        except (OSError, ValueError, KeyError, TypeError):
            return None
