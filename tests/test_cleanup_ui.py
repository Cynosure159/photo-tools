import pytest
from PyQt6.QtCore import Qt

from src.tasks.raw_cleanup import (
    build_raw_cleanup_request,
    execute_cleanup,
    generate_cleanup_preview,
)
from src.ui.raw_cleanup_page import RawCleanupPage
from tests.conftest import settle


@pytest.fixture
def photos(tmp_path):
    selected, source = tmp_path / "export", tmp_path / "source"
    selected.mkdir()
    source.mkdir()
    for x in "abc":
        (source / f"{x}.ARW").touch()
    return selected, source


def test_sort_search_exclude(app, photos, monkeypatch):
    selected, source = photos
    (selected / "b.jpg").touch()
    page = RawCleanupPage()
    page.selected.setText(str(selected))
    page.source.setText(str(source))
    page.table.sortByColumn(0, Qt.SortOrder.DescendingOrder)
    page.generate()
    settle(page)
    assert page.proxy.index(0, 0).data() == "c.ARW"
    for i in range(3):
        assert page.proxy.index(i, 5).data() == str(
            source / page.proxy.index(i, 0).data()
        )
    page.search.setText("c.ARW")
    page.table.selectRow(0)
    page.bulk[2].click()
    page.search.clear()
    assert page.plan.process_count == 1
    assert [
        r.name for r in page.plan.records if r.editable and r.status == "待执行"
    ] == ["a.ARW"]
    page.bulk[1].click()
    assert not page.run_button.isEnabled()
    page.search.setText("a.ARW")
    page.bulk[0].click()
    page.search.clear()
    calls = []
    monkeypatch.setattr("src.tasks.raw_cleanup.send2trash", calls.append)
    monkeypatch.setattr(
        "src.ui.dialogs.confirm_cleanup", lambda w, s, p, n: n == 1 and "1 个文件" in s
    )
    page.run_plan()
    settle(page)
    assert calls == [str(source / "a.ARW")]
    assert not page.run_button.isEnabled()


@pytest.mark.parametrize("mode", ["trash", "permanent"])
@pytest.mark.parametrize("export", [None, "a.webp", "z.jpg"])
def test_blocked(photos, mode, export, monkeypatch):
    selected, source = photos
    if export:
        (selected / export).touch()
    monkeypatch.setattr("src.tasks.raw_cleanup.send2trash", lambda p: pytest.fail(p))
    p = generate_cleanup_preview(
        build_raw_cleanup_request(
            selected_dir=selected, source_dir=source, delete_mode=mode
        )
    )
    assert p.notice and not p.process_count
    assert not execute_cleanup(p).processed
    assert len(list(source.iterdir())) == 3


def test_unknown_and_new_exports(photos):
    selected, source = photos
    for name in ("a.jpg", "b.webp", "z.jpg"):
        (selected / name).touch()
    p = generate_cleanup_preview(
        build_raw_cleanup_request(
            selected_dir=selected, source_dir=source, delete_mode="permanent"
        )
    )
    assert p.process_count == 1 and p.missing == (selected / "z.jpg",)
    (selected / "c.jpg").touch()
    with pytest.raises(ValueError, match="重新预览"):
        execute_cleanup(p)
    assert (source / "c.ARW").exists()


def test_repreview_retains_manual_choices(app, photos, monkeypatch):
    selected, source = photos
    (selected / "b.jpg").touch()
    page = RawCleanupPage()
    page.selected.setText(str(selected))
    page.source.setText(str(source))
    page.generate()
    settle(page)
    page.select({source / "c.ARW"}, False)
    page.search.setText("a.ARW")
    (selected / "a.jpg").touch()
    monkeypatch.setattr(page, "confirm", lambda p: True)
    monkeypatch.setattr(
        "src.tasks.raw_cleanup.send2trash", lambda path: pytest.fail(path)
    )
    page.run_plan()
    settle(page)
    assert "重新预览" in page.summary.text()
    page.generate()
    settle(page)
    assert not page.plan.process_count


def test_replaced_file(photos):
    selected, source = photos
    (selected / "b.jpg").touch()
    p = generate_cleanup_preview(
        build_raw_cleanup_request(
            selected_dir=selected, source_dir=source, delete_mode="permanent"
        )
    )
    (source / "a.ARW").write_bytes(b"replacement")
    from src.services.batch import retry

    result = execute_cleanup(p)
    assert result.records[0].status == "待核对"
    assert not retry(result).process_count
    assert (source / "a.ARW").exists()


def test_nested_pairing_suffix_and_sidecars(app, tmp_path):
    from dataclasses import replace

    source = tmp_path / "source"
    selected = source / "exports"
    for group in ("A", "B"):
        for root in (source, selected):
            (root / group).mkdir(parents=True)
        (source / group / "x.CR3").touch()
    (source / "B" / "x.xmp").touch()
    (selected / "A" / "x-编辑.jpg").touch()
    (selected / "A" / "missing.jpg").touch()
    request = build_raw_cleanup_request(
        selected_dir=selected,
        source_dir=source,
        delete_mode="trash",
        suffix="-编辑",
        recursive=True,
    )
    plan = generate_cleanup_preview(request)
    assert plan.total == 2 and plan.keep_count == 2 and len(plan.missing) == 1
    paired = generate_cleanup_preview(replace(request, paired=True))
    assert paired.process_count == 1 and paired.records[1].sidecars == (
        source / "B" / "x.xmp",
    )
    page = RawCleanupPage()
    page.bind(plan)
    page.suffix.setText("-编辑")
    assert "新增 1" in page.conversion.text()
    page.bind(paired)
    assert "未匹配" in page.unpaired.itemText(0)


def test_export_identity_and_case(tmp_path):
    source = tmp_path / "raw"
    source.mkdir()
    selected = source / "Exports"
    selected.mkdir()
    for name in ("a.jpg", "x-Edit.jpg"):
        (selected / name).touch()
    for name in ("x.ARW", "a.ARW", "x.JPG", "x.ARW.xmp"):
        (source / name).touch()
    alias = source / "exports"
    request = build_raw_cleanup_request(
        selected_dir=alias if alias.exists() else selected,
        source_dir=source,
        delete_mode="permanent",
        recursive=True,
        paired=True,
        suffix="-edit",
    )
    plan = generate_cleanup_preview(request)
    assert not plan.process_count and plan.total == 3
    assert [r.name for r in plan.records if r.sidecars] == ["x.ARW"]
