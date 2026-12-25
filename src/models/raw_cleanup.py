from dataclasses import dataclass
from pathlib import Path

from src.models.batch import Plan, Row, State

MODES = {"trash": "移动到回收站", "permanent": "永久删除"}


@dataclass(frozen=True)
class RawCleanupRequest:
    selected_dir: Path
    source_dir: Path
    delete_mode: str
    recursive: bool = False
    suffix: str = ""
    paired: bool = False


@dataclass(frozen=True, kw_only=True)
class CleanupRow(Row):
    sidecars: tuple[Path, ...] = ()
    identity: tuple[int, ...]
    matches: tuple[Path, ...] = ()
    mode: str = "trash"

    @property
    def matched(self):
        return bool(self.matches)

    @property
    def planned_action(self):
        return MODES[self.mode] if self.state == State.READY else self.status

    def details(self):
        return (
            super().details() + "\n" + "\n".join(map(str, self.matches + self.sidecars))
        )


@dataclass(frozen=True, kw_only=True)
class CleanupPlan(Plan):
    exports: tuple[Path, ...] = ()
    unknown: tuple[Path, ...] = ()
    missing: tuple[Path, ...] = ()

    @property
    def selected_count(self):
        return len(self.exports)

    @property
    def source_count(self):
        return len(self.records)

    @property
    def keep_count(self):
        return self.count(State.KEEP)

    @property
    def processed(self):
        return self.succeeded + self.failed

    @property
    def kept(self):
        return self.keep_count
