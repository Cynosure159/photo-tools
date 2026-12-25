import os
from pathlib import Path


def files(directory, progress):
    paths = []
    with os.scandir(directory) as entries:
        for entry in entries:
            if entry.is_file(follow_symlinks=False):
                paths.append(Path(entry.path))
                progress.scan(len(paths), entry.name)
    return tuple(sorted(paths, key=lambda p: (p.name.casefold(), p.name)))
