import pytest

from src.services.moves import execute_moves, restore_preview
from src.tasks.organize import RenameRequest, rename_preview
from src.ui.organize import RenamePage
from tests.conftest import settle


def test_rename_round_trip_and_conflict(tmp_path, app, monkeypatch):
    for name in ("a.JPG", "b.NEF", "Photo_0001.JPG"):
        (tmp_path / name).write_bytes(name.encode())
    page = RenamePage()
    page.source.setText(str(tmp_path))
    page.generate()
    settle(page)
    plan = page.plan
    assert plan.skipped == 1
    assert plan.records[1].target.name == "Photo_0002.NEF"
    monkeypatch.setattr("src.ui.moves.confirm_move", lambda *args: False)
    page.run_plan()
    assert (tmp_path / "b.NEF").exists() and not plan.journal.exists()
    plan.records[2].target.write_bytes(b"occupied")
    result = execute_moves(plan)
    assert result.succeeded == 1 and result.skipped == 2
    assert plan.records[2].target.read_bytes() == b"occupied"
    assert execute_moves(restore_preview(result.journal)).succeeded == 1
    assert (tmp_path / "b.NEF").read_bytes() == b"b.NEF"


def test_not_a_prefix(tmp_path):
    with pytest.raises(ValueError):
        rename_preview(RenameRequest(tmp_path, "../", 1, 2))


def test_archive_conflicts_and_missing(app, tmp_path):
    from src.models.batch import State
    from src.ui.organize import ArchivePage
    from tests.test_metadata import sample

    src = tmp_path / "source"
    out = tmp_path / "dest"
    out.mkdir()
    for group in "AB":
        (src / group).mkdir(parents=True)
        sample(src / group / "shared.jpg")
    sample(src / "ok.jpg")
    (src / "bad.jpg").touch()
    page = ArchivePage()
    page.source.setText(str(src))
    page.destination.setText(str(out))
    page.recursive.setChecked(True)
    page.generate()
    settle(page)
    assert page.plan.skipped == 2 and page.plan.count(State.REVIEW) == 1
    assert page.plan.process_count == 1
    result = execute_moves(page.plan)
    assert (out / "2021" / "02" / "03" / "ok.jpg").exists()
    assert execute_moves(restore_preview(result.journal)).succeeded == 1
    assert (src / "ok.jpg").exists()


def test_sidecar_and_newname(app, tmp_path):
    for name in ("a.NEF", "Photo_0001.ARW", "Photo_0001.xmp"):
        (tmp_path / name).touch()
    page = RenamePage()
    page.source.setText(str(tmp_path))
    page.generate()
    settle(page)
    assert page.plan.skipped == 1 and page.plan.records[1].sidecars
    page.search.setText("Photo_0002.ARW")
    assert page.proxy.rowCount() == 1
    with pytest.raises(ValueError):
        rename_preview(RenameRequest(tmp_path, "CON.", 1, 4))


def test_date_replaced_and_review_excluded(tmp_path, monkeypatch, app):
    from src.tasks.organize import ArchiveRequest, archive_preview
    from src.ui.organize import ArchivePage

    src = tmp_path / "src"
    out = tmp_path / "out"
    src.mkdir()
    out.mkdir()
    photo = src / "a.CR3"
    photo.touch()
    (src / "a.xmp").touch()

    def read(paths, progress):
        photo.write_bytes(b"new")
        return {photo: {"DateTimeOriginal": "2020:01:01 02:03:04"}}

    monkeypatch.setattr("src.infrastructure.photo_time.camera_metadata", read)
    plan = archive_preview(ArchiveRequest(src, out))
    assert not plan.process_count and plan.records[0].sidecars
    assert str(out) in ArchivePage().describe(plan)
    folder = out / "photos-batch"
    folder.mkdir()
    (folder / "moves.jsonl").touch()
    with pytest.raises(ValueError):
        archive_preview(ArchiveRequest(src, folder))


def test_new_sidecar_blocks_move(tmp_path):
    (tmp_path / "a.jpg").touch()
    plan = rename_preview(RenameRequest(tmp_path, "img", 1, 2))
    (tmp_path / "img01.XMP").touch()
    assert execute_moves(plan).skipped == 1
    assert (tmp_path / "a.jpg").exists()


def test_stop_last_check(tmp_path, monkeypatch):
    from src.services.batch import Progress
    from src.tasks import organize

    progress = Progress()
    (tmp_path / "x.jpg").touch()
    original = organize.sidecar_index

    def scan(paths):
        result = original(paths)
        if not isinstance(paths, tuple):
            progress.stop.set()
        return result

    monkeypatch.setattr(organize, "sidecar_index", scan)
    with pytest.raises(InterruptedError):
        rename_preview(RenameRequest(tmp_path, "img", 1, 2), progress)


@pytest.mark.parametrize("occupied", ["2021", "2021/02", "2021/02/03"])
def test_archive_individual_errors(tmp_path, monkeypatch, occupied):
    from datetime import datetime

    from src.infrastructure import photo_time
    from src.models.batch import State
    from src.tasks import organize
    from tests.test_metadata import sample

    src, out = tmp_path / "src", tmp_path / "out"
    src.mkdir()
    obstruction = out / occupied
    obstruction.parent.mkdir(parents=True)
    obstruction.touch()
    for name in "abc":
        sample(src / f"{name}.jpg")
    photo_time.write_photo(
        src / "c.jpg", src / "c.jpg", {"taken": datetime(2024, 1, 1)}
    )
    original = organize.files

    def scan(*args):
        result = original(*args)
        (src / "a.jpg").unlink()
        return result

    monkeypatch.setattr(organize, "files", scan)
    plan = organize.archive_preview(organize.ArchiveRequest(src, out))
    assert {r.name: r.state for r in plan.records} == {
        "a.jpg": State.REVIEW,
        "b.jpg": State.REVIEW,
        "c.jpg": State.READY,
    }
    assert str(obstruction) in next(
        r.message for r in plan.records if r.name == "b.jpg"
    )
    assert execute_moves(plan).succeeded == 1
    assert (out / "2024" / "01" / "01" / "c.jpg").is_file()
    assert obstruction.is_file() and (src / "b.jpg").is_file()


def test_stop_before_binding_and_between_moves(tmp_path, app, monkeypatch):
    from pathlib import Path

    from src.models.batch import State

    page = RenamePage()
    page.source.setText(str(tmp_path))
    for name in ("a.jpg", "b.jpg"):
        (tmp_path / name).touch()
    page.generate()
    assert page.job.wait(5000) and page.job.result.process_count == 2
    page.cancel()
    settle(page)
    assert page.plan is None and not page.run_button.isEnabled()
    page.generate()
    settle(page)
    rename = Path.rename

    def stop_after_first(path, target):
        result = rename(path, target)
        page.job.progress.stop.set()
        return result

    monkeypatch.setattr(Path, "rename", stop_after_first)
    monkeypatch.setattr(page, "confirm", lambda p: True)
    page.run_plan()
    settle(page)
    assert page.plan.succeeded == page.plan.count(State.PENDING) == 1
    assert page.retry.isEnabled()
    page.retry.click()
    assert [r.name for r in page.plan.records] == ["b.jpg"]
