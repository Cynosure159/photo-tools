from datetime import timedelta
from pathlib import Path
from time import perf_counter

from PyQt6.QtCore import Qt

from src.infrastructure import photo_time
from src.models.batch import Plan
from src.models.time_shift import TimeRow, TimeShiftRequest
from src.ui.time_shift_page import TimeShiftPage
from tests.conftest import settle
from tests.test_metadata import sample


def test_ten_thousand(app):
    page = TimeShiftPage()
    page.resize(1280, 800)
    page.show()
    app.processEvents()
    plan = Plan(
        request=TimeShiftRequest(
            (), None, timedelta(hours=1), ("taken", "modified", "created")
        ),
        records=tuple(
            TimeRow(path=Path(f"/sample/image{i:05}.jpg")) for i in range(10000)
        ),
    )
    a = perf_counter()
    page.bind(plan)
    app.processEvents()
    b = perf_counter()
    page.search.setText("002")
    app.processEvents()
    c = perf_counter()
    assert 0 < page.proxy.rowCount() < 10000
    page.search.clear()
    app.processEvents()
    d = perf_counter()
    page.table.sortByColumn(0, Qt.SortOrder.DescendingOrder)
    app.processEvents()
    e = perf_counter()
    assert page.proxy.index(0, 0).data() == "image09999.jpg"
    print(
        "10000 bind / filter / clear / sort ms",
        *[round(x * 1000, 1) for x in (b - a, c - b, d - c, e - d)],
    )
    page.close()


def test_cache_and_file_only(app, tmp_path, monkeypatch):
    sample(tmp_path / "a.jpg")
    page = TimeShiftPage()
    page.source.setText(str(tmp_path))
    page.amounts[1].setValue(1)
    page.generate()
    settle(page)
    with monkeypatch.context() as ctx:
        ctx.setattr(
            photo_time.Image,
            "open",
            lambda path: (_ for _ in ()).throw(AssertionError()),
        )
        page.amounts[1].setValue(2)
        page.generate()
        settle(page)
        assert page.plan.records[0].changes[0].after.hour == 6
        page.fields["taken"].setChecked(False)
        page.fields["modified"].setChecked(True)
        page.generate()
        settle(page)
        assert not page.plan.records[0].timestamps.error
    page.table.selectRow(0)
    page.pool.waitForDone()
    app.processEvents()
    assert not page.thumbnail.pixmap().isNull()


def test_sorted_selection_and_retained_offset(app, tmp_path):
    page = TimeShiftPage()
    page.source.setText(str(tmp_path))
    for name in "ab":
        sample(tmp_path / f"{name}.jpg")
    page.amounts[0].setValue(1)
    page.generate()
    settle(page)
    page.table.selectRow(0)
    page.table.sortByColumn(0, Qt.SortOrder.DescendingOrder)
    page.bulk[2].click()
    assert page.plan.records[0].status == "本次保留"
    page.amounts[0].setValue(2)
    page.generate()
    settle(page)
    assert page.plan.records[0].status == "本次保留"
