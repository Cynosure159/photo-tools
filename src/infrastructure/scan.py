import os
from pathlib import Path


def identity(path):
    st = path.stat()
    return st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size


def in_review(path):
    return (
        path.name.casefold().startswith("photos-") and (path / "moves.jsonl").exists()
    )


def files(directory, progress, recursive=False, exclude=()):
    if inside_review(directory):
        raise ValueError("待复核批次不参与扫描，请使用批次恢复")
    excluded = {identity(p)[:2] for p in exclude if p}
    paths = []
    pending = [directory]
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                if entry.is_file(follow_symlinks=False):
                    paths.append(Path(entry.path))
                    progress.scan(len(paths), entry.name)
                elif recursive and entry.is_dir(follow_symlinks=False):
                    path = Path(entry.path)
                    if identity(path)[:2] not in excluded and not in_review(path):
                        pending.append(path)
    return tuple(sorted(paths, key=lambda p: (p.name.casefold(), str(p))))


def sidecar_index(paths):
    from collections import defaultdict

    index = defaultdict(list)
    for p in paths:
        if p.suffix.lower() == ".xmp":
            index[p.parent, p.stem.casefold()].append(p)
    return index


def associated(path, index):
    return tuple(
        p
        for key in (path.stem, path.name)
        for p in index.get((path.parent, key.casefold()), ())
    )


def inside_review(path):
    root = path.resolve()
    return any(in_review(p) for p in (root, *root.parents))
