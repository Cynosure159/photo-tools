from dataclasses import dataclass, replace
from pathlib import Path

from src.models.batch import Plan, Row, State

MODES = {"trash": "移动到回收站", "permanent": "永久删除", "review": "移到待复核目录"}


@dataclass(frozen=True)
class RawCleanupRequest:
    selected_dir: Path
    source_dir: Path
    delete_mode: str
    recursive: bool = False
    suffix: str = ""
    paired: bool = False
    review: Path | None = None
    with_xmp: bool = False


@dataclass(frozen=True, kw_only=True)
class CleanupRow(Row):
    related: tuple[Path, ...] = ()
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
    source_stems: frozenset[str] = frozenset()
    candidates: tuple = ()
    exports: tuple[Path, ...] = ()
    unknown: tuple[Path, ...] = ()
    missing: tuple[Path, ...] = ()

    def select(self, paths, enabled):
        result = super().select(paths, enabled)
        if not self.request.with_xmp:
            return result
        kept = {r.path for r in result.records if r.state != State.READY}
        return replace(
            result,
            records=tuple(
                replace(r, state=State.KEEP, message="保留关联原片")
                if r.related and kept.intersection(r.related)
                else replace(r, state=State.READY, message="跟随整组移动")
                if r.related and r.state == State.KEEP
                else r
                for r in result.records
            ),
        )

    @property
    def selected_count(self):
        return len(self.exports)

    @property
    def source_count(self):
        return len(self.records)

    @property
    def keep_count(self):
        return sum(r.matched for r in self.records)

    @property
    def processed(self):
        return self.succeeded + self.failed

    @property
    def kept(self):
        return self.keep_count
