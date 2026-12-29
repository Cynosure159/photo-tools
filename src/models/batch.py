from dataclasses import dataclass, replace
from enum import Enum, auto
from pathlib import Path


class State(Enum):
    READY = auto()
    KEEP = auto()
    LINKED = auto()
    RESTORED = auto()
    EXCLUDED = auto()
    OK = auto()
    PARTIAL = auto()
    FAILED = auto()
    SKIP = auto()
    PENDING = auto()
    REVIEW = auto()


LABEL = {
    State.READY: "待执行",
    State.KEEP: "保留",
    State.LINKED: "随原片保留",
    State.RESTORED: "已恢复",
    State.EXCLUDED: "本次保留",
    State.OK: "成功",
    State.PARTIAL: "部分完成",
    State.FAILED: "失败",
    State.SKIP: "跳过",
    State.PENDING: "未处理",
    State.REVIEW: "待核对",
}
RETRY = {State.FAILED, State.PENDING, State.PARTIAL}


@dataclass(frozen=True, kw_only=True)
class Row:
    path: Path
    state: State = State.READY
    message: str = ""
    size: int = 0
    target: Path | None = None

    @property
    def name(self):
        return self.path.name

    @property
    def status(self):
        return LABEL[self.state]

    @property
    def editable(self):
        return self.state in (State.READY, State.EXCLUDED)

    @property
    def retryable(self):
        return self.state in RETRY

    def details(self):
        return f"{self.path}\n{self.target or ''}\n{self.message}"


@dataclass(frozen=True, kw_only=True)
class MoveRow(Row):
    sidecars: tuple[Path, ...] = ()
    related: tuple[Path, ...] = ()
    identity: tuple[int, ...]


@dataclass(frozen=True, kw_only=True)
class Plan:
    journal: Path | None = None
    request: object
    records: tuple[Row, ...]
    finished: bool = False
    notice: str = ""

    def select(self, paths, enabled):
        state = State.READY if enabled else State.EXCLUDED
        return replace(
            self,
            records=tuple(
                replace(r, state=state) if r.path in paths and r.editable else r
                for r in self.records
            ),
        )

    def count(self, state):
        return sum(r.state is state for r in self.records)

    @property
    def process_count(self):
        return self.count(State.READY)

    @property
    def succeeded(self):
        return self.count(State.OK)

    @property
    def failed(self):
        return self.count(State.FAILED)

    @property
    def skipped(self):
        return self.count(State.SKIP)

    @property
    def total(self):
        return len(self.records)


@dataclass(frozen=True, kw_only=True)
class MovePlan(Plan):
    def select(self, paths, enabled):
        result = super().select(paths, enabled)
        held = {
            r.path
            for r in result.records
            if r.state in (State.KEEP, State.EXCLUDED, State.REVIEW, State.SKIP)
        }

        def link(row):
            if not row.related or row.state not in (State.READY, State.LINKED):
                return row
            if held.intersection(row.related):
                return replace(row, state=State.LINKED, message="保留关联原片")
            if row.state == State.LINKED:
                return replace(row, state=State.READY, message="跟随整组移动")
            return row

        return replace(result, records=tuple(map(link, result.records)))
