from collections import defaultdict
from dataclasses import replace

from send2trash import send2trash

from src.infrastructure.formats import is_supported_photo
from src.infrastructure.scan import files, identity
from src.models.batch import State
from src.models.raw_cleanup import MODES, CleanupPlan, CleanupRow, RawCleanupRequest
from src.services.batch import Progress, execute
from src.services.moves import batch_name, check_location, execute_moves, nested


def build_raw_cleanup_request(
    *,
    selected_dir,
    source_dir,
    delete_mode,
    recursive=False,
    suffix="",
    paired=False,
    review=None,
    with_xmp=False,
):
    selected_dir, source_dir = selected_dir.resolve(), source_dir.resolve()
    if delete_mode not in MODES or source_dir.is_relative_to(selected_dir):
        raise ValueError("请选择独立的成片和原片目录及有效的清理方式")
    return RawCleanupRequest(
        selected_dir,
        source_dir,
        delete_mode,
        recursive,
        suffix,
        paired,
        review,
        with_xmp and delete_mode == "review",
    )


def exports(request, progress):
    paths = files(request.selected_dir, progress, request.recursive)
    return tuple(p for p in paths if is_supported_photo(p)), tuple(
        p for p in paths if not is_supported_photo(p)
    )


def key(path, suffix=""):
    stem = path.stem
    return stem.casefold().removesuffix(suffix.casefold())


def conversions(selected, stems, suffix):
    return [
        (p, key(p, suffix), key(p, suffix) in stems and key(p) not in stems)
        for p in selected
        if key(p) != key(p, suffix)
    ]


def generate_cleanup_preview(request, progress=None):
    progress = progress or Progress()
    if nested(request.selected_dir, request.source_dir):
        raise ValueError("成片和原片目录相同")
    root = None
    if request.delete_mode == "review":
        check_location(request.review, request.source_dir, request.selected_dir)
        root = request.review / batch_name()
    selected, unknown = exports(request, progress)
    all_files = files(
        request.source_dir, progress, request.recursive, [request.selected_dir]
    )
    sources = defaultdict(list)
    sidecars = defaultdict(list)
    specific = defaultdict(list)
    for p in all_files:
        if is_supported_photo(p):
            sources[key(p)].append(p)
        elif p.suffix.lower() == ".xmp":
            if is_supported_photo(p.with_suffix("")):
                specific[p.parent, key(p)].append(p)
            else:
                sidecars[p.parent, key(p)].append(p)
    matches = defaultdict(list)
    ambiguous = set()
    missing = []
    for p in selected:
        group = sources.get(key(p, request.suffix), [])
        if not group:
            missing.append(p)
        if request.paired and request.recursive:
            relative = p.parent.relative_to(request.selected_dir)
            group = [
                x for x in group if x.parent.relative_to(request.source_dir) == relative
            ] or group
        if len({x.parent for x in group}) > 1:
            ambiguous.update(group)
        for x in group:
            matches[x].append(p)
    uncertain = {k for p in unknown for k in (key(p), key(p, request.suffix))}
    original = {key(p) for p in selected if key(p) != key(p, request.suffix)}
    block = ""
    if not selected:
        block = "无可识别成片，禁止清理"
    elif len(missing) == len(selected):
        block = "零匹配，请检查目录、改名规则和子目录"
    rows = []
    for path in all_files:
        if not is_supported_photo(path):
            continue
        progress.scan(len(rows) + 1, path)
        stem = key(path)
        paired = tuple(matches[path])
        if paired:
            state = State.KEEP
            message = "同名或后缀匹配"
            if path in ambiguous:
                state = State.REVIEW
                message = "跨目录同名，全部保留待核对"
        elif stem in uncertain:
            state, message = State.REVIEW, "同名成片格式未知"
        elif stem in original:
            state, message = State.REVIEW, "转换前同名"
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
                matches=paired,
                mode=request.delete_mode,
                target=root / path.relative_to(request.source_dir) if root else None,
                size=stamp[-1],
                identity=stamp,
                sidecars=tuple(
                    sidecars[path.parent, stem]
                    + specific[path.parent, path.name.casefold()]
                ),
            )
        )
    if root and request.with_xmp:
        linked = defaultdict(list)
        for row in rows:
            for sidecar in row.sidecars:
                linked[sidecar].append(row.path)
        for path, related in linked.items():
            stamp = identity(path)
            rows.append(
                CleanupRow(
                    path=path,
                    identity=stamp,
                    mode="review",
                    related=tuple(related),
                    message="跟随整组移动",
                    size=stamp[-1],
                    target=root / path.relative_to(request.source_dir),
                )
            )
    return CleanupPlan(
        journal=root / "moves.jsonl" if root else None,
        request=request,
        records=tuple(rows),
        source_stems=frozenset(sources),
        candidates=tuple((r.path, r.matches) for r in rows if r.matches),
        exports=selected,
        unknown=unknown,
        missing=tuple(missing),
        notice=block,
    ).select(set(), False)


def execute_cleanup(plan, progress=None):
    progress = progress or Progress()
    if plan.process_count and exports(plan.request, Progress(progress.emit)) != (
        plan.exports,
        plan.unknown,
    ):
        raise ValueError("成片已变化，请重新预览并确认")

    if plan.journal:
        remaining = {}

        def check(row):
            if not row.related:
                return
            parent = row.path.parent
            if parent not in remaining:
                remaining[parent] = {
                    s
                    for p in parent.iterdir()
                    if is_supported_photo(p)
                    for s in (key(p), p.name.casefold())
                }
            if key(row.path) in remaining[parent]:
                return "关联原片仍在原位置，保留旁车"

        return execute_moves(plan, progress, check)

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
