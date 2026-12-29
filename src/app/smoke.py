"""Exercise the packaged Qt event loop with a private batch."""

from pathlib import Path
from tempfile import TemporaryDirectory

import piexif
from PIL import Image
from PyQt6.QtCore import QEventLoop, QTimer


def smoke(window):
    with TemporaryDirectory() as name:
        base = Path(name)
        source = base / "originals"
        exports = base / "exports"
        source.mkdir()
        exports.mkdir()
        tags = piexif.dump({"Exif": {36867: b"2024:05:01 12:00:00"}})
        for file in (source / "a.jpg", source / "b.jpg", exports / "a.jpg"):
            Image.new("RGB", (16, 12), "red").save(file, exif=tags, dpi=(300, 300))
        for i, expected in enumerate((2, 1)):
            window.tabs.setCurrentIndex(i)
            page = window.tabs.currentWidget()
            page.source.setText(str(source))
            if i == 0:
                page.amounts[1].setValue(1)
            else:
                page.selected.setText(str(exports))
            loop = QEventLoop()
            page.busyChanged.connect(lambda running: None if running else loop.quit())
            QTimer.singleShot(15000, loop.quit)
            page.preview.click()
            if page.job:
                loop.exec()
            if page.job:
                page.cancel()
                page.job.wait()
                raise TimeoutError("预览超时")
            if (
                not page.plan
                or page.plan.process_count != expected
                or page.proxy.rowCount() != 2
            ):
                raise RuntimeError(page.summary.text())
        window.close()
    return 0
