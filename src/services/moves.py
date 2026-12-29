import json
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from src.infrastructure.scan import associated, identity, inside_review, sidecar_index
from src.models.batch import MovePlan, MoveRow, State
from src.services.batch import Progress, execute


def batch_name():
    return datetime.now().strftime("photos-%Y%m%d-%H%M%S-%f")


def nested(root, path):
    path = path.resolve()
    return any(parent.samefile(root) for parent in (path, *path.parents))


def check_location(root, *sources):
    if not root or not root.is_dir():
        raise ValueError("请选择已存在的待复核目录")
    if inside_review(root):
        raise ValueError("请选择待复核批次之外的目录")
    if any(nested(root, p) or nested(p, root) for p in sources):
        raise ValueError("待复核目录与扫描目录不可嵌套")
    if root.stat().st_dev != sources[0].stat().st_dev:
        raise ValueError("请选择同一磁盘")


def execute_moves(plan, progress=None, check=None):
    journal = plan.journal
    if journal:
        journal.parent.mkdir(parents=True, exist_ok=True)

    moved = {}
    if not journal:
        with plan.request.open(encoding="utf-8") as stream:
            for line in stream:
                source, dest, stamp, *_ = json.loads(line)
                if (
                    not Path(dest).exists()
                    and Path(source).is_file()
                    and identity(Path(source)) == tuple(stamp)
                ):
                    moved[Path(dest)] = (Path(source), tuple(stamp))
    if journal and journal.exists():
        with journal.open(encoding="utf-8") as stream:
            for line in stream:
                source, dest, stamp, *_ = json.loads(line)
                moved[Path(source)] = (Path(dest), tuple(stamp))

    failed = set()
    sidecars = {}

    def move_one(row):
        for path in row.related:
            if path not in moved:
                if path in failed:
                    raise OSError("关联原片尚未移动")
                return replace(row, state=State.REVIEW, message="请重新预览关联原片")
            dest, stamp = moved[path]
            if identity(dest) != stamp:
                raise OSError("关联原片已变化")
        if identity(row.path) != row.identity:
            return replace(row, state=State.REVIEW, message="文件已变化")
        if check:
            reason = check(row)
            if reason:
                return replace(row, state=State.REVIEW, message=reason)
        target = row.target
        target.parent.mkdir(parents=True, exist_ok=True)
        if journal and isinstance(row, MoveRow):
            if target.parent not in sidecars:
                sidecars[target.parent] = sidecar_index(target.parent.iterdir())
            if associated(target, sidecars[target.parent]):
                return replace(row, state=State.SKIP, message="目标已有旁车")
        if target.exists():
            return replace(row, state=State.SKIP, message="目标冲突，未覆盖")
        if row.path.stat().st_dev != target.parent.stat().st_dev:
            raise ValueError("目标跨磁盘")
        if journal:
            item = json.dumps(
                [str(row.path), str(target), row.identity, list(map(str, row.related))],
                ensure_ascii=False,
            )
            with journal.open("ab", buffering=0) as log:
                position = log.tell()
                row.path.rename(target)
                try:
                    data = (item + "\n").encode()
                    if log.write(data) != len(data):
                        raise OSError("记录写入不完整")
                except OSError:
                    target.rename(row.path)
                    log.truncate(position)
                    raise
        else:
            row.path.rename(target)
        moved[row.path] = (target, row.identity)
        return replace(row, state=State.OK, message="已移动")

    def move(row):
        try:
            return move_one(row)
        except OSError:
            failed.add(row.path)
            raise

    result = execute(plan, move, progress)
    return replace(
        result, notice=f"恢复记录 {journal}" if journal and result.succeeded else ""
    )


def restore_preview(journal, progress=None):
    rows = []
    by_original = {}
    blocked = set()
    progress = progress or Progress()
    with journal.open(encoding="utf-8") as f:
        for i, line in enumerate(f, 1):
            original, current, stamp, *links = json.loads(line)
            connections = links[0] if links else []
            target, path = Path(original), Path(current)
            progress.scan(i, path)
            state, message = State.READY, "移回原位"
            if (
                target.exists()
                and not path.exists()
                and identity(target) == tuple(stamp)
            ):
                state, message = State.RESTORED, "已恢复"
            elif target.exists():
                state, message = State.SKIP, "原位置冲突，未覆盖"
            elif not path.is_file() or identity(path) != tuple(stamp):
                state, message = State.REVIEW, "文件不存在或已变化"
            by_original[target] = path
            related = tuple(by_original[Path(x)] for x in connections)
            if not links and path.suffix.lower() == ".xmp":
                state, message = State.REVIEW, "缺少旁车关联记录"
            if related and any(x in blocked for x in related):
                state, message = State.SKIP, "关联原片无法恢复"
            if state != State.READY and not (
                target.exists()
                and not path.exists()
                and identity(target) == tuple(stamp)
            ):
                blocked.add(path)
            rows.append(
                MoveRow(
                    path=path,
                    target=target,
                    state=state,
                    message=message,
                    identity=tuple(stamp),
                    related=related,
                )
            )
    return MovePlan(request=journal, records=tuple(rows))
