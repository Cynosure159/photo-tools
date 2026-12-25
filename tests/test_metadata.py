import io
import os
import time
from datetime import datetime, timedelta
from unittest.mock import Mock

import piexif
import pytest
from PIL import Image
from PyQt6.QtCore import Qt

from src.infrastructure import photo_time
from src.models.batch import State
from src.models.time_shift import TimeShiftRequest
from src.services.batch import Progress
from src.tasks.time_shift import execute_time_shift, generate_preview, retry_time
from src.ui.main_window import MainWindow
from tests.conftest import settle


def sample(path):
    img = Image.new("RGB", (12, 14), "green")
    buf = io.BytesIO()
    img.save(buf, "JPEG")
    tags = {
        "0th": {306: b"2020:01:02 03:04:05", 274: 6},
        "Exif": {36867: b"2021:02:03 04:05:06", 36868: b"2022:03:04 05:06:07"},
        "GPS": {1: b"N", 2: ((12, 1), (0, 1), (0, 1))},
        "1st": {},
        "thumbnail": buf.getvalue(),
    }
    img.save(path, dpi=(300, 300), icc_profile=b"profile", exif=piexif.dump(tags))


def plan(path, *fields, **kwargs):
    return generate_preview(
        TimeShiftRequest(
            (path,), None, timedelta(hours=1), fields or ("taken",), **kwargs
        )
    )


def test_only_primary_tag_changes(tmp_path):
    path = tmp_path / "a.jpg"
    sample(path)
    before = path.read_bytes()
    stamp = path.stat()
    with Image.open(path) as im:
        pixels = im.tobytes()
    result = execute_time_shift(plan(path))
    assert result.succeeded == 1, result.records
    assert path.read_bytes() == before.replace(b"04:05:06", b"05:05:06", 1)
    assert path.stat().st_mtime_ns == stamp.st_mtime_ns
    assert path.stat().st_mode == stamp.st_mode
    if hasattr(stamp, "st_birthtime"):
        assert path.stat().st_birthtime == stamp.st_birthtime
    with Image.open(path) as im:
        assert im.info["dpi"] == (300, 300) and im.tobytes() == pixels
        assert im.getexif()[274] == 6 and im.info["icc_profile"] == b"profile"


def test_fill_and_copy(tmp_path):
    path = tmp_path / "a.jpg"
    out = tmp_path / "out"
    Image.new("RGB", (8, 8)).save(
        path, exif=piexif.dump({"0th": {306: b"2020:01:02 03:04:05"}})
    )
    original = path.read_bytes()
    assert plan(path).skipped == 1
    p = plan(path, output=out, fill="image")
    assert execute_time_shift(p).succeeded == 1
    assert path.read_bytes() == original
    assert photo_time.read_photo_timestamps(out / path.name).taken_at == datetime(
        2020, 1, 2, 4, 4, 5
    )
    assert plan(path, output=out, fill="image").skipped == 1


def test_fill_taken_and_shift_image_time(tmp_path):
    path = tmp_path / "two.jpg"
    Image.new("RGB", (8, 8)).save(
        path, exif=piexif.dump({"0th": {306: b"2020:01:02 03:04:05", 274: 6}})
    )
    result = execute_time_shift(plan(path, "taken", "image", fill="image"))
    assert result.succeeded == 1, result.records[0].message
    times = photo_time.read_photo_timestamps(path)
    assert times.taken_at == times.image_at == datetime(2020, 1, 2, 4, 4, 5)
    assert times.digitized_at is None
    with Image.open(path) as img:
        assert img.getexif()[274] == 6


def test_partial_and_stop_retry(tmp_path, monkeypatch):
    path = tmp_path / "a.jpg"
    sample(path)
    stamp = photo_time.read_photo_timestamps(path).modified_at
    progress = Progress()
    progress.stop.set()
    stopped = execute_time_shift(plan(path, "taken", "modified"), progress)
    assert stopped.count(State.PENDING) == 1
    with monkeypatch.context() as m:
        m.setattr(os, "replace", Mock(side_effect=OSError("busy")))
        result = execute_time_shift(retry_time(stopped))
    assert result.count(State.PARTIAL) == 1
    assert photo_time.read_photo_timestamps(path).taken_at.hour == 4
    retry = retry_time(result)
    assert [c.field for c in retry.records[0].changes] == ["taken"]
    assert execute_time_shift(retry).succeeded == 1
    assert photo_time.read_photo_timestamps(path).modified_at == stamp + timedelta(
        hours=1
    )


def test_missing_tiff_unreadable_readonly(tmp_path):
    path = tmp_path / "a.jpg"
    Image.new("RGB", (8, 8)).save(path)
    assert execute_time_shift(plan(path, "taken", "modified")).count(State.PARTIAL) == 1
    path.write_bytes(b"broken")
    assert plan(path).skipped == 1
    sample(path)
    path.chmod(0o444)
    try:
        assert execute_time_shift(plan(path)).failed == 1
    finally:
        path.chmod(0o644)
    tiff = tmp_path / "a.tif"
    sample(tiff)
    assert plan(tiff).skipped == 1
    assert plan(tiff, "modified").process_count == 1


@pytest.mark.parametrize("month", [1, 7])
def test_platform_file_times(tmp_path, month):
    import sys

    path = tmp_path / "时间样片.jpg"
    sample(path)
    original = path.read_bytes()
    created = datetime(2024, month, 10, 10, 15, 20)
    modified = created + timedelta(days=1)
    if sys.platform == "win32":
        photo_time.set_created_time(path, created)
        assert path.stat().st_birthtime == created.timestamp()
    os.utime(path, (modified.timestamp(), modified.timestamp()))
    stamp = photo_time.birth(path)
    preview = plan(path, "created", "modified")
    creation, modification = preview.records[0].changes
    assert modification.after == modified + timedelta(hours=1)
    result = execute_time_shift(preview)
    if sys.platform == "win32":
        assert creation.after == created + timedelta(hours=1)
        assert result.succeeded == 1
        assert path.stat().st_birthtime == creation.after.timestamp()
    else:
        assert creation.state == State.SKIP and creation.after is None
        assert result.count(State.PARTIAL) == 1
        assert photo_time.birth(path) == stamp
    assert path.stat().st_mtime == modification.after.timestamp()
    assert path.read_bytes() == original


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="POSIX timezone simulation")
def test_dst():
    old = os.environ.get("TZ")
    try:
        os.environ["TZ"] = "America/New_York"
        time.tzset()
        for month, hour in [(1, 5), (7, 4)]:
            ft = photo_time._datetime_to_filetime(datetime(2024, month, 1))
            ticks = ft.dwHighDateTime << 32 | ft.dwLowDateTime
            assert datetime(1601, 1, 1) + timedelta(
                microseconds=ticks // 10
            ) == datetime(2024, month, 1, hour)
    finally:
        if old:
            os.environ["TZ"] = old
        else:
            os.environ.pop("TZ")
        time.tzset()


def test_busy_and_missing_directory(app, tmp_path):
    window = MainWindow()
    page = window.tabs.widget(0)
    page.source.setText(str(tmp_path / "gone"))
    page.amounts[1].setValue(1)
    page.generate()
    job = page.job
    page.generate()
    assert job and page.job == job and not page.inputs.isEnabled()
    assert not window.tabs.isTabEnabled(1)
    settle(page)
    assert page.plan is None and "gone" in page.summary.text()
    assert window.tabs.isTabEnabled(1)
    page.source.setText(str(tmp_path))
    for name in "ab":
        sample(tmp_path / f"{name}.jpg")
    page.generate()
    settle(page)
    page.table.sortByColumn(0, Qt.SortOrder.DescendingOrder)
    assert page.proxy.index(0, 0).data() == "b.jpg"
    assert page.proxy.record(page.proxy.index(0, 0)).path == tmp_path / "b.jpg"
    page.amounts[1].setValue(2)
    assert page.plan is None and not page.table.model().rowCount()


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="POSIX")
def test_dst_gap(tmp_path):
    old = os.environ.get("TZ")
    try:
        os.environ["TZ"] = "America/New_York"
        time.tzset()
        path = tmp_path / "gap.jpg"
        path.touch()
        stamp = datetime(2024, 3, 10, 1, 30).timestamp()
        os.utime(path, (stamp, stamp))
        assert not plan(path, "modified").process_count
    finally:
        if old:
            os.environ["TZ"] = old
        else:
            os.environ.pop("TZ")
        time.tzset()


def test_retry_copy_replaced(app, tmp_path, monkeypatch):
    path = tmp_path / "a.jpg"
    sample(path)
    with monkeypatch.context() as m:
        m.setattr(photo_time, "set_modified_time", Mock(side_effect=PermissionError))
        result = execute_time_shift(
            plan(path, "taken", "modified", output=tmp_path / "out")
        )
    window = MainWindow()
    page = window.tabs.widget(0)
    page.bind(result)
    page.table.selectRow(0)
    dest = tmp_path / "out" / path.name
    assert page.focus_path == dest
    page.pool.waitForDone()
    page.retry_failed()
    assert page.plan.request.fields == ("modified",)
    assert not page.inputs.isEnabled() and page.cache is None
    dest.write_bytes(b"new")
    assert execute_time_shift(page.plan).count(State.REVIEW) == 1


def test_close_after_completion(tmp_path, app, monkeypatch):
    from PyQt6.QtWidgets import QMessageBox

    window = MainWindow()
    window.show()
    page = window.tabs.widget(0)
    page.source.setText(str(tmp_path))
    page.amounts[0].setValue(1)
    page.generate()

    def finish(dialog):
        settle(page)
        for b in dialog.buttons():
            if "等待" in b.text():
                b.click()

    monkeypatch.setattr(QMessageBox, "exec", finish)
    assert window.close() and not window.closing


@pytest.mark.skipif(
    os.uname().sysname != "Darwin" if hasattr(os, "uname") else True, reason="macOS"
)
def test_mac_tags(tmp_path):
    import subprocess

    path = tmp_path / "tagged.jpg"
    sample(path)
    subprocess.run(["xattr", "-w", "user.test", "tag", path], check=True)
    assert execute_time_shift(plan(path)).succeeded
    assert subprocess.check_output(["xattr", "-p", "user.test", path]).strip() == b"tag"
