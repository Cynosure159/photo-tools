from datetime import datetime, timedelta

import piexif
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
