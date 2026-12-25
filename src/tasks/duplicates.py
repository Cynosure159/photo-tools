from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from src.infrastructure.formats import is_supported_photo
from src.infrastructure.scan import associated, files, identity, sidecar_index
from src.models.batch import MoveRow, Plan, State
from src.services.batch import Progress
from src.services.moves import batch_name, check_location, execute_moves

BLOCK = 1024 * 1024


@dataclass(frozen=True)
class DuplicateRequest:
    source: Path
    review: Path
    recursive: bool = False


@dataclass(frozen=True, kw_only=True)
class DuplicateRow(MoveRow):
    original: Path | None = None
    original_stamp: tuple = ()


def identical(left, right, progress):
    with left.open("rb") as a, right.open("rb") as b:
        while True:
            if progress.stop.is_set():
                raise InterruptedError("已停止比较")
            data = a.read(BLOCK)
            if data != b.read(BLOCK):
                return False
            if not data:
                return True


def duplicate_preview(request, progress=None):
    progress = progress or Progress()
    check_location(request.review, request.source)
    root = request.review / batch_name()
    sizes = defaultdict(list)
    stamps = {}
    rows = []
    paths = files(request.source, progress, request.recursive)
    sidecars = sidecar_index(paths)
    for path in paths:
        if is_supported_photo(path):
            try:
                stamps[path] = identity(path)
            except OSError as exc:
                rows.append(
                    DuplicateRow(
                        path=path,
                        state=State.REVIEW,
                        identity=(),
                        message=str(exc),
                        sidecars=associated(path, sidecars),
                    )
                )
                continue
            sizes[stamps[path][-1]].append(path)
    for size, paths in sizes.items():
        if len(paths) < 2:
            continue
        pending = [(paths, 0)]
        while pending:
            group, offset = pending.pop()
            length = min(BLOCK, max(1024, 8 * BLOCK // len(group)))
            parts = defaultdict(list)
            for path in group:
                progress.scan(len(stamps), path)
                try:
                    with path.open("rb") as stream:
                        stream.seek(offset)
                        parts[stream.read(length)].append(path)
                except OSError as exc:
                    rows.append(
                        DuplicateRow(
                            path=path,
                            state=State.REVIEW,
                            message=str(exc),
                            sidecars=associated(path, sidecars),
                            identity=stamps[path],
                        )
                    )
            for matches in parts.values():
                if len(matches) < 2:
                    continue
                if offset + length < size:
                    pending.append((matches, offset + length))
                    continue
                first, *copies = matches
                rows.append(
                    DuplicateRow(
                        path=first,
                        state=State.KEEP,
                        identity=stamps[first],
                        message="保留首份",
                        size=size,
                        sidecars=associated(first, sidecars),
                    )
                )
                for path in copies:
                    rows.append(
                        DuplicateRow(
                            path=path,
                            target=root / path.relative_to(request.source),
                            identity=stamps[path],
                            original=first,
                            original_stamp=stamps[first],
                            message=f"内容相同 · 保留 {first}",
                            size=size,
                            sidecars=associated(path, sidecars),
                        )
                    )
    return Plan(request=request, records=tuple(rows), journal=root / "moves.jsonl")


def move_duplicates(plan, progress=None):
    def check(row):
        if not row.original.is_file() or identity(row.original) != row.original_stamp:
            return "保留的照片已变化，请重新比较"
        if not identical(row.original, row.path, Progress()):
            return "内容不同，请重新比较"

    return execute_moves(plan, progress, check)
