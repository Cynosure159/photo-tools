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
    assert undo.skipped == 2
    assert execute_moves(undo).succeeded == 1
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


def test_review_not_rescanned(tmp_path):
    from dataclasses import replace

    req = setup_batch(tmp_path)
    plan = generate_cleanup_preview(req)
    execute_cleanup(plan)
    assert not generate_cleanup_preview(
        replace(req, source_dir=tmp_path, delete_mode="permanent", with_xmp=False)
    ).process_count


def test_xmp_retry_and_missing_dependency(tmp_path, monkeypatch):
    from pathlib import Path

    from src.services.batch import retry

    req = setup_batch(tmp_path)
    plan = generate_cleanup_preview(req)
    original = Path.rename

    def busy(path, target):
        if path.suffix == ".CR3":
            raise OSError("busy")
        return original(path, target)

    with monkeypatch.context() as m:
        m.setattr(Path, "rename", busy)
        result = execute_cleanup(plan)
    assert result.failed == 2
    assert execute_cleanup(retry(result)).succeeded == 2
    assert restore_preview(plan.journal).process_count == 3


@pytest.mark.parametrize("change", ["renamed", "new"])
def test_sidecar_group_changes(tmp_path, change):
    req = setup_batch(tmp_path)
    plan = generate_cleanup_preview(req)
    cam = req.source_dir / "cam"
    if change == "renamed":
        (cam / "b.CR3").rename(cam / "other.CR3")
    else:
        (cam / "b.RAF").touch()
    execute_cleanup(plan)
    assert (cam / "b.xmp").exists()


def test_short_write(tmp_path, monkeypatch):
    from pathlib import Path

    req = setup_batch(tmp_path)
    plan = generate_cleanup_preview(req)
    original = Path.open

    def limited(path, mode="r", **kwargs):
        stream = original(path, mode, **kwargs)
        if mode == "ab" and stream.tell():
            write = stream.write
            stream.write = lambda data: write(data[:3])
        return stream

    with monkeypatch.context() as m:
        m.setattr(Path, "open", limited)
        result = execute_cleanup(plan)
    assert result.succeeded == 1
    assert restore_preview(plan.journal).process_count == 1


def test_recover_partial_batch(tmp_path):
    req = setup_batch(tmp_path)
    result = execute_cleanup(generate_cleanup_preview(req))
    undo = restore_preview(result.journal)
    xmp = next(r.path for r in undo.records if r.related)
    assert execute_moves(undo.select({xmp}, False)).succeeded == 2
    assert execute_moves(restore_preview(result.journal)).succeeded == 1


def test_nested_alias(tmp_path):
    from dataclasses import replace

    req = setup_batch(tmp_path)
    alias = tmp_path / "SOURCE"
    if not alias.exists():
        alias = req.source_dir
    with pytest.raises(ValueError):
        generate_cleanup_preview(
            replace(
                req,
                selected_dir=alias,
                source_dir=req.source_dir / "cam",
                delete_mode="trash",
            )
        )


def test_recovery_exclusions_and_alias(tmp_path):
    req = setup_batch(tmp_path)
    result = execute_cleanup(generate_cleanup_preview(req))
    undo = restore_preview(result.journal)
    assert (
        undo.select(
            {next(r.path for r in undo.records if r.path.suffix == ".CR3")}, False
        ).process_count
        == 1
    )
    from src.infrastructure.scan import files
    from src.services.batch import Progress

    folder = result.journal.parent
    alias = folder.with_name(folder.name.upper())
    with pytest.raises(ValueError):
        files((alias if alias.exists() else folder) / "cam", Progress())


def test_resolved_review_root(tmp_path):
    from dataclasses import replace

    req = setup_batch(tmp_path)
    link = tmp_path / "alias"
    try:
        link.symlink_to(req.source_dir / "cam", target_is_directory=True)
    except OSError:
        pytest.skip("directory links unavailable")
    with pytest.raises(ValueError):
        generate_cleanup_preview(replace(req, review=link))


def test_linked_xmp_stays_with_kept_or_restored_original(tmp_path):
    req = setup_batch(tmp_path)
    extra = req.selected_dir / "b.jpg"
    extra.touch()
    assert not generate_cleanup_preview(req).process_count
    extra.unlink()
    other = req.source_dir / "c.ARW"
    other.touch()
    result = execute_cleanup(generate_cleanup_preview(req))
    undo = restore_preview(result.journal)
    c = next(r.path for r in undo.records if r.name == "c.ARW")
    assert execute_moves(undo.select({c}, False)).succeeded == 3
    remaining = restore_preview(result.journal)
    assert not remaining.select({c}, False).process_count
