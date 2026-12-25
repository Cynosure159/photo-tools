import pytest

from src.services.moves import execute_moves, restore_preview
from src.tasks.raw_cleanup import (
    build_raw_cleanup_request,
    execute_cleanup,
    generate_cleanup_preview,
)


def setup_batch(tmp_path):
    source, selected, review = [
        tmp_path / name for name in ("source", "exports", "review")
    ]
    for d in [source, selected, review]:
        d.mkdir()
    (source / "cam").mkdir()
    for name in ("a.ARW", "b.CR3", "b.jpg", "b.xmp"):
        (source / "cam" / name).write_bytes(name.encode())
    (selected / "a.jpg").touch()
    return build_raw_cleanup_request(
        selected_dir=selected,
        source_dir=source,
        delete_mode="review",
        recursive=True,
        with_xmp=True,
        review=review,
    )


def test_move_group_restore(tmp_path):
    req = setup_batch(tmp_path)
    plan = generate_cleanup_preview(req)
    assert plan.process_count == 3
    b = req.source_dir / "cam" / "b.CR3"
    assert plan.select({b}, False).process_count == 1
    result = execute_cleanup(plan)
    assert result.succeeded == 3
    assert (plan.journal.parent / "cam" / "b.xmp").exists()
    b.write_bytes(b"new")
    undo = restore_preview(plan.journal)
    assert undo.skipped == 1
    assert execute_moves(undo).succeeded == 2
    assert b.read_bytes() == b"new"


def test_group_failure_nested(tmp_path):
    from dataclasses import replace

    req = setup_batch(tmp_path)
    with pytest.raises(ValueError):
        generate_cleanup_preview(replace(req, review=req.source_dir / "cam"))
    plan = generate_cleanup_preview(req)
    (req.source_dir / "cam" / "b.jpg").write_bytes(b"new")
    assert execute_cleanup(plan).succeeded == 1
    assert (req.source_dir / "cam" / "b.xmp").exists()
