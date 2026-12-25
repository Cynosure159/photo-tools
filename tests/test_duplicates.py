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
