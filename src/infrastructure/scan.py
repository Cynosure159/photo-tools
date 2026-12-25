import os
from pathlib import Path


def identity(path):
    st = path.stat()
    return st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size


def files(directory, progress, recursive=False, exclude=()):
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
                    if identity(path)[:2] not in excluded:
                        pending.append(path)
    return tuple(sorted(paths, key=lambda p: (p.name.casefold(), str(p))))
