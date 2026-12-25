from dataclasses import dataclass, replace
from enum import Enum, auto
from pathlib import Path


class State(Enum):
    READY = auto()
    KEEP = auto()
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
