from collections import defaultdict
from dataclasses import replace

from send2trash import send2trash

from src.infrastructure.photo_time import is_supported_photo
from src.infrastructure.scan import files, identity
from src.models.batch import State
from src.models.raw_cleanup import MODES, CleanupPlan, CleanupRow, RawCleanupRequest
from src.services.batch import Progress, execute


def build_raw_cleanup_request(*, selected_dir, source_dir, delete_mode):
    if delete_mode not in MODES or selected_dir.resolve() == source_dir.resolve():
        raise ValueError("请选择不同的成片和原片目录及有效的清理方式")
    return RawCleanupRequest(selected_dir, source_dir, delete_mode)


def exports(request, progress):
    paths = files(request.selected_dir, progress)
    return tuple(p for p in paths if is_supported_photo(p)), tuple(
        p for p in paths if not is_supported_photo(p)
    )


def generate_cleanup_preview(request, progress=None):
    progress = progress or Progress()
    selected, unknown = exports(request, progress)
    sources = [p for p in files(request.source_dir, progress) if is_supported_photo(p)]
    by_stem = defaultdict(list)
    for path in selected:
        by_stem[path.stem.casefold()].append(path)
    uncertain = {p.stem.casefold() for p in unknown}
    stems = {p.stem.casefold() for p in sources}
    missing = tuple(p for p in selected if p.stem.casefold() not in stems)
    block = ""
    if not selected:
        block = "无可识别成片，禁止清理"
    elif len(missing) == len(selected):
        block = "零匹配，请检查目录、改名规则和子目录"
    rows = []
    for i, path in enumerate(sources, 1):
        progress.scan(i, path)
        key = path.stem.casefold()
        matches = tuple(by_stem[key])
        if matches:
            state, message = State.KEEP, "同名"
        elif key in uncertain:
            state, message = State.REVIEW, "同名成片格式未知"
        elif block:
            state, message = State.REVIEW, block
        else:
            state, message = State.READY, "未匹配"
        stamp = identity(path)
        rows.append(
            CleanupRow(
                path=path,
                state=state,
                message=message,
                matches=matches,
                mode=request.delete_mode,
                size=stamp[-1],
                identity=stamp,
            )
        )
    return CleanupPlan(
        request=request,
        records=tuple(rows),
        exports=selected,
        unknown=unknown,
        missing=missing,
        notice=block,
    )


def execute_cleanup(plan, progress=None):
    progress = progress or Progress()
    if plan.process_count and exports(plan.request, Progress(progress.emit)) != (
        plan.exports,
        plan.unknown,
    ):
        raise ValueError("成片已变化，请重新预览并确认")

    def remove(row):
        if identity(row.path) != row.identity:
            return replace(row, state=State.REVIEW, message="原片已变化，请重新预览")
        if row.mode == "trash":
            send2trash(str(row.path))
        elif row.mode == "permanent":
            row.path.unlink()
        else:
            raise ValueError("未知操作")
        return replace(row, state=State.OK, message=MODES[row.mode])

    return execute(plan, remove, progress)
