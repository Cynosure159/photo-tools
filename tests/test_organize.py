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
