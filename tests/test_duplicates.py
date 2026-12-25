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
    assert plan.records[-1].sidecars == (src / "c.xmp",)
    changed = src / "c.jpg"
    stamp = changed.stat()
    changed.write_bytes(b"diff")
    os.utime(changed, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    assert not move_duplicates(plan).succeeded and changed.exists()
