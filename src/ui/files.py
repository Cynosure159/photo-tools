import sys
from pathlib import Path

from PIL import Image, ImageOps
from PyQt6.QtCore import QObject, QProcess, QRunnable, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices, QImage
from PyQt6.QtWidgets import QLineEdit

from src.infrastructure.photo_time import read_photo_timestamps


class DirectoryEdit(QLineEdit):
    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [
            Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()
        ]
        if len(paths) == 1 and paths[0].is_dir():
            self.setText(str(paths[0]))
            event.acceptProposedAction()


def locate(path):
    if sys.platform == "darwin":
        QProcess.startDetached("open", ["-R", str(path)])
    elif sys.platform == "win32":
        QProcess.startDetached("explorer.exe", ["/select,", str(path)])
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))


class Loaded(QObject):
    ready = pyqtSignal(object, object, str)


class Thumbnail(QRunnable):
    def __init__(self, path):
        super().__init__()
        self.path = path
        self.loaded = Loaded()

    def run(self):
        picture = QImage()
        text = ""
        try:
            t = read_photo_timestamps(self.path)
            text = (
                f"拍摄 {t.taken_at or '—'} · 修改 {t.modified_at}"
                f" · 创建 {t.created_at or '—'}"
            )
            with Image.open(self.path) as image:
                image.thumbnail((110, 90))
                raw = ImageOps.exif_transpose(image).convert("RGBA")
                picture = QImage(
                    raw.tobytes(), raw.width, raw.height, QImage.Format.Format_RGBA8888
                ).copy()
        except Exception:
            text += "  无法读取缩略图"
        self.loaded.ready.emit(self.path, picture, text)
