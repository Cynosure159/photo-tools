from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path

from src.infrastructure.formats import is_supported_photo
from src.infrastructure.scan import files, identity
from src.models.batch import MoveRow, Plan, State
from src.services.batch import Progress
from src.services.moves import batch_name


@dataclass(frozen=True)
class RenameRequest:
    source: Path
    prefix: str
    start: int
    width: int
    recursive: bool = False


def destination_plan(request, rows):
    destinations = Counter(str(r.target).casefold() for r in rows if r.target)

    def checked(row):
        target = row.target
        if not target:
            return row
        if target == row.path:
            return replace(row, state=State.SKIP, message="路径不变")
        if target.exists() or destinations[str(target).casefold()] > 1:
            return replace(row, state=State.SKIP, message="目标重名，跳过")
        return row

    return Plan(
        request=request,
        records=tuple(map(checked, rows)),
        journal=request.source / "PhotoTools-History" / (batch_name() + ".jsonl"),
    )


def rename_preview(request, progress=None):
    progress = progress or Progress()
    if any(c in request.prefix for c in '<>:"/\\|?*') or request.prefix.startswith("."):
        raise ValueError("前缀请使用可见的文件名字符，不含路径符号")
    rows = []
    for path in files(request.source, progress, request.recursive):
        if not is_supported_photo(path):
            continue
        progress.scan(len(rows) + 1, path)
        number = str(request.start + len(rows)).zfill(request.width)
        name = request.prefix + number + path.suffix
        target = path.with_name(name)
        if target.stem.upper() in {
            f"{label}{i}" for label in ("COM", "LPT") for i in range(1, 10)
        }:
            raise ValueError("该前缀和序号产生 Windows 保留名称")
        rows.append(
            MoveRow(path=path, target=target, identity=identity(path), message="重命名")
        )
    return destination_plan(request, rows)


@dataclass(frozen=True)
class ArchiveRequest:
    source: Path
    destination: Path
    recursive: bool = False


def archive_preview(request, progress=None):
    from src.infrastructure.photo_time import camera_metadata, read_photo_timestamps
    from src.services.moves import check_location

    progress = progress or Progress()
    check_location(request.destination, request.source)
    paths = [
        p
        for p in files(request.source, progress, request.recursive)
        if is_supported_photo(p)
    ]
    metadata = camera_metadata(paths, progress)
    rows = []
    for i, path in enumerate(paths, 1):
        progress.scan(i, path)
        try:
            stamp = identity(path)
            info = read_photo_timestamps(path, external=metadata.get(path))
            if not info.taken_at:
                raise ValueError(info.error or "缺少拍摄时间")
            date = info.taken_at.strftime("%Y/%m/%d")
            target = request.destination / date / path.name
            row = MoveRow(
                path=path,
                target=target,
                identity=stamp,
                message=f"拍摄于 {info.taken_at}",
            )
        except (ValueError, OSError) as exc:
            row = MoveRow(path=path, state=State.REVIEW, identity=(), message=str(exc))
        rows.append(row)
    return destination_plan(request, rows)
