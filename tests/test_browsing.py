from datetime import datetime, timedelta
from pathlib import Path
from time import perf_counter

import pytest
from PyQt6.QtCore import Qt

from src.infrastructure import photo_time
from src.models.time_shift import Change, TimePlan, TimeRow, TimeShiftRequest
from src.ui.time_shift_page import TimeShiftPage
from tests.conftest import settle
from tests.test_metadata import sample


def test_ten_thousand(app):
    page = TimeShiftPage()
    page.resize(1280, 800)
    page.show()
    app.processEvents()
    request = TimeShiftRequest(
        (), None, timedelta(hours=1), ("taken", "modified", "digitized")
    )

    def record(i):
        start = datetime(2024, 5, 1, 21) + timedelta(seconds=i)
        changes = []
        for index, field in enumerate(request.fields):
            before = start + timedelta(minutes=index)
            changes.append(Change(field, before, before + request.offset))
        return TimeRow(path=Path(f"/sample/image{i:05}.jpg"), changes=tuple(changes))

    plan = TimePlan(request=request, records=tuple(record(i) for i in range(10000)))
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
    assert page.proxy.index(0, 3).data() == "2024-05-02 00:46:39"
    assert "将修改 10000 张" in page.summary.text()
    assert "跨日 2920 张" in page.summary.text()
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


@pytest.mark.parametrize(
    "extension,small,backup",
    [
        ("nef", None, "PreviewImage"),
        ("cr3", "base64:eA==", "PreviewImage"),
        ("rw2", None, "JpgFromRaw"),
        ("arw", "valid", None),
    ],
)
def test_camera_preview_only_on_selection(
    app, tmp_path, monkeypatch, extension, small, backup
):
    import base64
    import io
    import json
    from types import SimpleNamespace

    from PIL import Image

    path = tmp_path / f"相机 A.{extension}"
    path.touch()
    preview = io.BytesIO()
    Image.new("RGB", (200, 100)).save(preview, format="JPEG")
    payload = "base64:" + base64.b64encode(preview.getvalue()).decode()
    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        item = {"SourceFile": str(path), "DateTimeOriginal": "2024:06:01 10:02:03"}
        if "-b" in cmd:
            item["Orientation"] = 6
        if "-ThumbnailImage" in cmd and small:
            item["ThumbnailImage"] = payload if small == "valid" else small
        if backup and f"-{backup}" in cmd:
            item[backup] = payload
        return SimpleNamespace(stdout=json.dumps([item]).encode())

    monkeypatch.setattr(photo_time.shutil, "which", lambda _: "exiftool")
    monkeypatch.setattr(photo_time.subprocess, "run", run)
    page = TimeShiftPage()
    page.set_files([path])
    page.amounts[1].setValue(1)
    page.generate()
    settle(page)
    assert len(calls) == 1 and "-b" not in calls[0]
    assert page.plan.skipped == 1
    page.table.selectRow(0)
    page.pool.waitForDone()
    app.processEvents()
    assert "-ThumbnailImage" in calls[1] and "-PreviewImage" not in calls[1]
    if backup:
        assert len(calls) == 3 and f"-{backup}" in calls[2]
    else:
        assert len(calls) == 2
    assert "2024-06-01 10:02:03" in page.detail.toPlainText()
    thumb = page.thumbnail.pixmap()
    assert 0 < thumb.width() < thumb.height() <= 90


def test_missing_camera_decoder_keeps_details(app, tmp_path, monkeypatch):
    from src.ui.files import Thumbnail

    path = tmp_path / "unknown.cr3"
    path.write_bytes(b"no preview")
    monkeypatch.setattr(photo_time.shutil, "which", lambda _: None)
    worker = Thumbnail(path)
    replies = []
    worker.loaded.ready.connect(lambda *args: replies.append(args))
    worker.run()
    file, image, text = replies.pop()
    assert file == path and image.isNull()
    assert "修改" in text and "无法读取缩略图" in text
