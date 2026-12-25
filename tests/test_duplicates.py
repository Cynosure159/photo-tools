from src.models.batch import State
from src.services.moves import execute_moves, restore_preview
from src.tasks.duplicates import (
    BLOCK,
    DuplicateRequest,
    duplicate_preview,
    move_duplicates,
)


def test_exact_duplicates(tmp_path, monkeypatch):
    src = tmp_path / "src"
    out = tmp_path / "out"
    src.mkdir()
    out.mkdir()
    data = b"A" * BLOCK
    for name, end in (("a", b"x"), ("b", b"x"), ("c", b"y"), ("d", b"zz")):
        (src / (name + ".jpg")).write_bytes(data + end)
    plan = duplicate_preview(DuplicateRequest(src, out))
    assert [r.name for r in plan.records] == ["a.jpg", "b.jpg"]
    assert plan.process_count == 1
    assert move_duplicates(plan).succeeded == 1
    assert (src / "a.jpg").exists()
    assert execute_moves(restore_preview(plan.journal)).succeeded == 1
    plan = duplicate_preview(plan.request)
    (src / "a.jpg").unlink()
    assert move_duplicates(plan).count(State.REVIEW) == 1
    assert (src / "b.jpg").exists()


def test_equal_size_changed_and_unreadable(tmp_path, monkeypatch):
    import os
    from pathlib import Path

    src = tmp_path / "src"
    out = tmp_path / "out"
    src.mkdir()
    out.mkdir()
    for x in "abc":
        (src / f"{x}.jpg").write_bytes(b"same")
    (src / "a.xmp").touch()
    (src / "c.xmp").touch()
    original = Path.open

    def denied(path, *args, **kwargs):
        if path.name == "a.jpg":
            raise PermissionError("busy")
        return original(path, *args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(Path, "open", denied)
        plan = duplicate_preview(DuplicateRequest(src, out))
    assert plan.process_count == 1 and plan.records[0].name == "a.jpg"
    assert plan.records[0].sidecars == (src / "a.xmp",)
    assert plan.records[-1].sidecars == (src / "c.xmp",)
    changed = src / "c.jpg"
    stamp = changed.stat()
    changed.write_bytes(b"diff")
    os.utime(changed, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    assert not move_duplicates(plan).succeeded and changed.exists()


def test_group_reads_and_retry(tmp_path, monkeypatch, app):
    from pathlib import Path

    from src.services.batch import Progress, retry
    from src.ui.duplicates import DuplicatesPage

    src = tmp_path / "src"
    out = tmp_path / "out"
    src.mkdir()
    out.mkdir()
    for n in range(32):
        (src / f"{n}.tif").write_bytes(bytes([n]))
    (src / "copy.tif").write_bytes(bytes([0]))
    original = Path.open
    calls = []

    def read(path, *args, **kwargs):
        calls.append(path)
        return original(path, *args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(Path, "open", read)
        plan = duplicate_preview(DuplicateRequest(src, out))
    assert len(calls) == 33
    stop = Progress()
    stop.stop.set()
    assert "重复组 1" in DuplicatesPage().describe(retry(move_duplicates(plan, stop)))


def test_cross_block_reads_and_missing_attributes(tmp_path, monkeypatch):
    from collections import Counter
    from pathlib import Path

    from src.tasks import duplicates

    src, out = tmp_path / "src", tmp_path / "out"
    src.mkdir()
    out.mkdir()
    for name, suffix in [("a", b"0"), ("b", b"1"), ("c", b"1"), ("d", b"2")]:
        (src / f"{name}.arw").write_bytes(b"x" * BLOCK + suffix)
    (src / "a.xmp").touch()
    stat, read = duplicates.identity, Path.open
    calls = Counter()

    def identify(path):
        if path.name == "a.arw":
            raise PermissionError("occupied")
        return stat(path)

    def opened(path, *args, **kwargs):
        calls[path.name] += 1
        return read(path, *args, **kwargs)

    monkeypatch.setattr(duplicates, "identity", identify)
    monkeypatch.setattr(Path, "open", opened)
    result = duplicate_preview(DuplicateRequest(src, out))
    assert calls == {"b.arw": 2, "c.arw": 2, "d.arw": 2}
    assert result.records[0].state == State.REVIEW
    assert result.records[0].sidecars == (src / "a.xmp",)
    assert [r.name for r in result.records if r.state == State.READY] == ["c.arw"]
