from datetime import datetime, timedelta

import piexif
import pytest
from PIL import Image

from src.infrastructure.formats import FORMATS, file_filter
from src.infrastructure.photo_time import read_photo_timestamps
from src.models.time_shift import TimeShiftRequest
from src.tasks.time_shift import execute_time_shift, generate_preview


def test_reference_and_body(tmp_path):
    paths = []
    for body in "AB":
        p = tmp_path / f"{body}.jpg"
        paths.append(p)
        Image.new("RGB", (8, 8)).save(
            p,
            exif=piexif.dump(
                {
                    "0th": {272: b"CAM"},
                    "Exif": {42033: body.encode(), 36867: b"2024:02:02 00:03:26"},
                }
            ),
        )
    req = TimeShiftRequest(
        tuple(paths),
        None,
        timedelta(),
        ("taken", "modified"),
        reference=paths[1],
        correct=datetime(2024, 2, 1, 23, 59, 59),
        body="@reference",
        follow=True,
    )
    plan = generate_preview(req)
    assert plan.process_count == 1 and plan.request.offset == timedelta(seconds=-207)
    assert execute_time_shift(plan).succeeded == 1
    t = read_photo_timestamps(paths[1])
    assert t.modified_at == t.taken_at == req.correct
    assert read_photo_timestamps(paths[0]).taken_at.day == 2


def test_camera_formats(tmp_path):
    paths = []
    for ext, cap in FORMATS.items():
        assert ext in file_filter()
        if not cap.write_exif:
            p = tmp_path / ("a" + ext)
            p.touch()
            paths.append(p)
    plan = generate_preview(
        TimeShiftRequest(tuple(paths), None, timedelta(hours=1), ("modified", "taken"))
    )
    assert all(r.changes[0].after and not r.changes[1].after for r in plan.records)


def test_follow_selected_raw_in_mixed_directory(tmp_path, monkeypatch, app):
    from PyQt6.QtWidgets import QFileDialog

    from src.models.batch import State
    from src.ui.time_shift_page import TimeShiftPage
    from tests.conftest import settle
    from tests.test_metadata import sample

    raw, jpeg, missing = (tmp_path / name for name in ("a.CR3", "a.jpg", "b.NEF"))
    raw.touch()
    missing.touch()
    sample(jpeg)
    monkeypatch.setattr(
        "src.infrastructure.photo_time.camera_metadata",
        lambda paths, progress: {raw: {"DateTimeOriginal": "2024:01:03 01:02:03"}},
    )
    page = TimeShiftPage()
    page.source.setText(str(tmp_path))
    page.fields["taken"].setChecked(False)
    page.follow.setChecked(True)
    page.generate()
    settle(page)
    assert {r.path: r.state for r in page.plan.records} == {
        raw: State.READY,
        jpeg: State.READY,
        missing: State.REVIEW,
    }

    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *args: ([str(raw)], ""))
    page.choose_files()
    assert page.plan is None and not page.run_button.isEnabled()
    page.generate()
    settle(page)
    assert [r.path for r in page.plan.records] == [raw]
    assert page.plan.request.fields == ("modified",)
    assert page.plan.records[0].changes[0].after == datetime(2024, 1, 3, 1, 2, 3)
    untouched = {p: p.stat().st_mtime_ns for p in (jpeg, missing)}
    assert execute_time_shift(page.plan).succeeded == 1
    assert read_photo_timestamps(raw, exif=False).modified_at == datetime(
        2024, 1, 3, 1, 2, 3
    )
    assert {p: p.stat().st_mtime_ns for p in untouched} == untouched


def test_repeat_error_follow(tmp_path, monkeypatch):
    from unittest.mock import Mock

    from src.tasks.time_shift import retry_time
    from tests.test_metadata import sample

    p = tmp_path / "x.jpg"
    sample(p)
    plan = generate_preview(
        TimeShiftRequest(
            (p,), None, timedelta(hours=1), ("taken", "modified"), follow=True
        )
    )
    with monkeypatch.context() as m:
        m.setattr(
            "src.infrastructure.photo_time.write_photo",
            Mock(side_effect=OSError("busy")),
        )
        spy = Mock()
        m.setattr("src.infrastructure.photo_time.set_modified_time", spy)
        for _ in range(2):
            plan = retry_time(execute_time_shift(plan))
        spy.assert_not_called()
    result = execute_time_shift(plan)
    assert result.succeeded and "失败" not in result.records[0].message


def test_body_before_copy_collision(tmp_path, app):
    from src.infrastructure.photo_time import camera_name
    from src.ui.time_shift_page import TimeShiftPage

    assert not camera_name("CAM", None)
    paths = []
    for serial in "AB":
        path = tmp_path / serial / "a.jpg"
        path.parent.mkdir()
        Image.new("RGB", (8, 8)).save(
            path,
            exif=piexif.dump(
                {
                    "0th": {272: b"CAM"},
                    "Exif": {42033: serial.encode(), 36867: b"2024:02:02 00:03:26"},
                }
            ),
        )
        paths.append(path)
    page = TimeShiftPage()
    page.set_files(paths)
    page.output.setText(str(tmp_path / "out"))
    page.body.setText("CAM A")
    page.reference.setText(str(paths[1]))
    plan = generate_preview(page.request())
    assert plan.process_count == 1 and plan.records[0].editable


def test_field_scope_and_retention(app, tmp_path):
    from dataclasses import replace

    from src.models.batch import Plan, State
    from src.models.time_shift import Change, TimeRow
    from src.ui.time_shift_page import TimeShiftPage

    page = TimeShiftPage()
    a, b = tmp_path / "a.jpg", tmp_path / "b.jpg"
    t = datetime(2024, 2, 2, 23)
    x = Change("taken", t, t)
    y = Change("modified", t, t + timedelta(hours=2))
    req = TimeShiftRequest(
        (a, b), None, timedelta(hours=2), ("taken", "modified"), follow=True
    )
    p = Plan(
        request=req,
        records=(TimeRow(path=a, changes=(x, y)), TimeRow(path=b, changes=(y,))),
    )
    assert "跨日 2 张" in page.describe(p)
    assert "跟随" not in page.describe(
        replace(p, records=(TimeRow(path=a, changes=(x,)),))
    )
    page.bind(p)
    page.select({a}, False)
    assert "拍摄时间1张" not in page.describe(page.plan)
    page.bind(replace(p, records=(TimeRow(path=a, state=State.SKIP),)))
    page.bind(p)
    assert page.plan.records[0].state == State.EXCLUDED


def test_copy_exclusion_before_collision(tmp_path):
    paths = []
    for group in "AB":
        p = tmp_path / group / "a.jpg"
        p.parent.mkdir()
        p.touch()
        paths.append(p)
    req = TimeShiftRequest(
        tuple(paths), None, timedelta(hours=1), ("modified",), output=tmp_path / "out"
    )
    assert generate_preview(req).process_count == 0
    plan = generate_preview(req, kept={paths[0]})
    assert plan.process_count == 1 and plan.records[1].status == "待执行"
    assert plan.select({paths[0]}, True).process_count == 0


def test_selected_source_stays_selected(tmp_path, app):
    from src.ui.time_shift_page import TimeShiftPage
    from tests.conftest import settle

    paths = []
    for group in "AB":
        p = tmp_path / group / "a.jpg"
        p.parent.mkdir()
        p.touch()
        paths.append(p)
    page = TimeShiftPage()
    page.set_files(paths)
    page.output.setText(str(tmp_path / "out"))
    page.fields["taken"].setChecked(False)
    page.fields["modified"].setChecked(True)
    page.amounts[1].setValue(1)
    page.generate()
    settle(page)
    page.select({paths[0]}, True)
    page.amounts[1].setValue(2)
    page.generate()
    settle(page)
    assert page.plan.process_count == 1 and page.plan.records[0].status == "待执行"


def test_fill_day(tmp_path, app):
    from src.ui.time_shift_page import TimeShiftPage

    path = tmp_path / "a.jpg"
    Image.new("RGB", (8, 8)).save(
        path, exif=piexif.dump({"0th": {306: b"2020:01:02 23:30:05"}})
    )
    req = TimeShiftRequest((path,), None, timedelta(hours=1), ("taken",), fill="image")
    assert "跨日 1 张" in TimeShiftPage().describe(generate_preview(req))


@pytest.mark.parametrize("reference", [False, True])
def test_changed_camera_source(tmp_path, monkeypatch, reference):
    from src.models.batch import State

    photo = tmp_path / "a.CR3"
    photo.touch()
    good = tmp_path / "b.CR3"
    good.touch()

    def read(paths, progress):
        result = {p: {"DateTimeOriginal": "2024:01:03 01:02:03"} for p in paths}
        photo.write_bytes(b"different photo")
        return result

    monkeypatch.setattr("src.infrastructure.photo_time.camera_metadata", read)
    req = TimeShiftRequest(
        (photo, good),
        None,
        timedelta(),
        ("modified",),
        follow=True,
        reference=photo if reference else None,
        correct=datetime(2024, 1, 3, 1, 3, 3),
    )
    if reference:
        with pytest.raises(ValueError, match="参照照片已变化"):
            generate_preview(req)
    else:
        plan = generate_preview(req)
        assert plan.records[0].state == State.REVIEW
        stamp = photo.stat().st_mtime_ns
        assert execute_time_shift(plan).succeeded == 1
        assert photo.stat().st_mtime_ns == stamp
        assert read_photo_timestamps(good, exif=False).modified_at == datetime(
            2024, 1, 3, 1, 2, 3
        )


@pytest.mark.parametrize("include_reference", [False, True])
def test_cached_preview_rejects_changed_reference(tmp_path, app, include_reference):
    from PyQt6.QtCore import QDateTime

    from src.ui.time_shift_page import TimeShiftPage
    from tests.conftest import settle
    from tests.test_metadata import sample

    ref, other = tmp_path / "ref.jpg", tmp_path / "other.jpg"
    sample(ref)
    sample(other)
    page = TimeShiftPage()
    page.set_files([ref, other] if include_reference else [other])
    page.same.setChecked(False)
    page.reference.setText(str(ref))
    page.correct.setDateTime(QDateTime(datetime(2021, 2, 3, 4, 10, 6)))
    page.generate()
    settle(page)
    assert page.plan.request.offset == timedelta(minutes=5)
    replacement = tmp_path / "new.jpg"
    Image.new("RGB", (8, 8)).save(
        replacement, exif=piexif.dump({"Exif": {36867: b"2021:02:03 03:05:06"}})
    )
    replacement.replace(ref)
    for _ in range(2):
        page.generate()
        settle(page)
        assert page.plan is None and not page.run_button.isEnabled()
        assert "参照照片已变化" in page.summary.text()
    page.refresh_input()
    settle(page)
    assert page.plan.request.offset == timedelta(minutes=65)
    assert read_photo_timestamps(other).taken_at.hour == 4


def test_cached_changed_camera_stays_on_hold(tmp_path, monkeypatch, app):
    from src.models.batch import State
    from src.ui.time_shift_page import TimeShiftPage
    from tests.conftest import settle

    path = tmp_path / "a.CR3"
    path.touch()
    calls = []

    def read(paths, progress):
        calls.append(tuple(paths))
        if len(calls) == 1:
            path.write_bytes(b"replacement")
        return {path: {"DateTimeOriginal": "2024:01:01 01:02:03"}}

    monkeypatch.setattr("src.infrastructure.photo_time.camera_metadata", read)
    page = TimeShiftPage()
    page.set_files([path])
    page.fields["modified"].setChecked(True)
    for hours in (1, 2):
        page.amounts[1].setValue(hours)
        page.generate()
        settle(page)
        assert page.plan.records[0].state == State.REVIEW
        assert not page.run_button.isEnabled()
    assert len(calls) == 1
    page.refresh_input()
    settle(page)
    assert len(calls) == 2 and page.plan.process_count == 1
