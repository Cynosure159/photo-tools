import csv
import os
import sys

import pytest
from PyQt6.QtWidgets import QFileDialog, QInputDialog

from scripts.build_app import archive_macos_app
from src.app.smoke import smoke
from src.ui.dialogs import confirm_cleanup
from src.ui.main_window import MainWindow


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS 应用包")
def test_macos_archive_layout(tmp_path):
    bundle = tmp_path / "photo-tools.app"
    binary = bundle / "Contents" / "MacOS" / "photo-tools"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"program")
    binary.chmod(0o755)
    link = bundle / "Contents" / "entry"
    link.symlink_to("MacOS/photo-tools")
    dest = tmp_path / "unzipped"
    unpacked = archive_macos_app(bundle, dest)
    assert unpacked == dest / binary.relative_to(tmp_path)
    assert os.access(unpacked, os.X_OK)
    restored = dest / link.relative_to(tmp_path)
    assert restored.is_symlink() and restored.samefile(unpacked)


def test_window_smoke_and_csv(app, tmp_path, monkeypatch):
    window = MainWindow()
    window.show()
    assert smoke(window) == 0
    path = tmp_path / "batch.csv"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(path), ""))
    page = window.tabs.widget(1)
    page.export.click()
    with path.open(encoding="utf-8-sig", newline="") as f:
        header, first, second = list(csv.reader(f))
    assert header[0] == "原片" and first[0] == "a.jpg" and second[0] == "b.jpg"


def test_permanent_phrase(app, monkeypatch):
    window = MainWindow()

    def answer(dialog):
        assert "永久删除 2 个文件" == dialog.okButtonText()
        dialog.setTextValue(text)
        return 1

    monkeypatch.setattr(QInputDialog, "exec", answer)
    for text, accepted in [("", False), ("删除", False), ("永久删除", True)]:
        assert confirm_cleanup(window, "样片", True, 2) == accepted
