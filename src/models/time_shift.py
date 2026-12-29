from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path

from src.models.batch import LABEL, Plan, Row, State

NAMES = {
    "taken": "拍摄时间",
    "digitized": "数字化时间",
    "image": "图像修改时间",
    "modified": "修改时间",
    "created": "创建时间",
}


@dataclass(frozen=True)
class TimeShiftRequest:
    paths: tuple[Path, ...]
    directory: Path | None
    offset: timedelta
    fields: tuple[str, ...]
    output: Path | None = None
    fill: str = ""
    reference: Path | None = None
    correct: datetime | None = None
    body: str = ""
    follow: bool = False


@dataclass(frozen=True)
class Change:
    field: str
    before: datetime | None
    after: datetime | None
    state: State = State.READY
    reason: str = ""
    follow: bool = False

    def describe(self):
        return (
            f"{NAMES[self.field]} {self.before or '—'} → {self.after or '—'}"
            f"  {LABEL[self.state]} {self.reason}"
        )


@dataclass(frozen=True, kw_only=True)
class TimeRow(Row):
    changes: tuple[Change, ...] = ()
    timestamps: object = None
    stamp: tuple = ()
    copied: bool = False

    @property
    def retryable(self):
        return super().retryable and any(
            c.state in (State.READY, State.FAILED) for c in self.changes
        )

    def value(self, key, after):
        for c in self.changes:
            if c.field == key:
                return c.after if after else c.before
        return None

    def details(self):
        return super().details() + "\n" + "\n".join(c.describe() for c in self.changes)


@dataclass(frozen=True, kw_only=True)
class TimePlan(Plan):
    reference_stamp: tuple = ()

    def select(self, paths, enabled):
        result = super().select(paths, enabled)
        if not self.request.output:
            return result
        names = Counter(
            r.name.casefold() for r in result.records if r.state == State.READY
        )
        if not any(n > 1 for n in names.values()):
            return result
        return replace(
            result,
            records=tuple(
                replace(r, state=State.EXCLUDED, message="副本同名，请只勾选一个")
                if r.state == State.READY and names[r.name.casefold()] > 1
                else r
                for r in result.records
            ),
        )
