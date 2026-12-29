from collections import Counter
from dataclasses import replace
from threading import Event
from time import monotonic

from src.models.batch import LABEL, State


def totals(counts):
    return "  ·  ".join(
        f"{LABEL[s]} {counts[s]}"
        for s in (
            State.OK,
            State.PARTIAL,
            State.FAILED,
            State.SKIP,
            State.PENDING,
            State.REVIEW,
            State.KEEP,
            State.EXCLUDED,
            State.LINKED,
            State.RESTORED,
        )
    )


class Progress:
    def __init__(self, emit=lambda text: None):
        self.emit = emit
        self.stop = Event()
        self.last = 0

    def report(self, message):
        if monotonic() - self.last > 0.08:
            self.emit(message)
            self.last = monotonic()

    def scan(self, n, path):
        if self.stop.is_set():
            raise InterruptedError("已停止预览")
        self.report(f"已发现 {n} · {path}")


def execute(plan, operation, progress=None):
    if plan.finished:
        raise ValueError("请重新生成预览")
    progress = progress or Progress()
    records = []
    counts = Counter()
    total = plan.process_count
    counts[State.PENDING] = total
    for row in plan.records:
        if row.state is State.READY:
            if progress.stop.is_set():
                row = replace(row, state=State.PENDING)
            else:
                progress.report(
                    f"{total - counts[State.PENDING] + 1}/{total}"
                    f"  {row.name}  {totals(counts)}"
                )
                try:
                    row = operation(row)
                except Exception as exc:
                    row = replace(row, state=State.FAILED, message=str(exc))
                counts[State.PENDING] -= 1
        if row.state is not State.PENDING:
            counts[row.state] += 1
        records.append(row)
    return replace(plan, records=tuple(records), finished=True)


def retry(plan):
    return replace(
        plan,
        finished=False,
        records=tuple(
            replace(r, state=State.READY)
            for r in plan.records
            if r.state in (State.PENDING, State.FAILED)
        ),
    )
