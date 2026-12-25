import json
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from src.infrastructure.scan import identity
from src.models.batch import MoveRow, Plan, State
from src.services.batch import Progress, execute


def batch_name():
    return datetime.now().strftime("photos-%Y%m%d-%H%M%S-%f")


def check_location(root, *sources):
    if not root or not root.is_dir():
        raise ValueError("请选择已存在的待复核目录")
    if any(
        root.resolve().is_relative_to(p.resolve())
        or p.resolve().is_relative_to(root.resolve())
        for p in sources
    ):
        raise ValueError("待复核目录与扫描目录不可嵌套")
    if root.stat().st_dev != sources[0].stat().st_dev:
        raise ValueError("请选择同一磁盘")


def execute_moves(plan, progress=None, check=None):
    journal = plan.journal
    if journal:
        journal.parent.mkdir(parents=True, exist_ok=True)

    def move(row):
        if identity(row.path) != row.identity:
            return replace(row, state=State.REVIEW, message="文件已变化")
        if check:
            reason = check(row)
            if reason:
                return replace(row, state=State.REVIEW, message=reason)
        target = row.target
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            return replace(row, state=State.SKIP, message="目标冲突，未覆盖")
        if row.path.stat().st_dev != target.parent.stat().st_dev:
            raise ValueError("目标跨磁盘")
        if journal:
            item = json.dumps(
                [str(row.path), str(target), row.identity], ensure_ascii=False
            )
            with journal.open("a", encoding="utf-8") as log:
                row.path.rename(target)
                try:
                    log.write(item + "\n")
                    log.flush()
                except OSError:
                    target.rename(row.path)
                    raise
        else:
            row.path.rename(target)
        return replace(row, state=State.OK, message="已移动")

    result = execute(plan, move, progress)
    return replace(
        result, notice=f"恢复记录 {journal}" if journal and result.succeeded else ""
    )


def restore_preview(journal, progress=None):
    rows = []
    progress = progress or Progress()
    with journal.open(encoding="utf-8") as f:
        for i, line in enumerate(f, 1):
            original, current, stamp = json.loads(line)
            target, path = Path(original), Path(current)
            progress.scan(i, path)
            state, message = State.READY, "移回原位"
            if target.exists():
                state, message = State.SKIP, "原位置冲突，未覆盖"
            elif not path.is_file() or identity(path) != tuple(stamp):
                state, message = State.REVIEW, "文件不存在或已变化"
            rows.append(
                MoveRow(
                    path=path,
                    target=target,
                    state=state,
                    message=message,
                    identity=tuple(stamp),
                )
            )
    return Plan(request=journal, records=tuple(rows))
