import base64
import io
import sys
from pathlib import Path

from PIL import Image, ImageOps
from PyQt6.QtCore import QObject, QProcess, QRunnable, Qt, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices, QImage, QImageReader
from PyQt6.QtWidgets import QLineEdit

from src.infrastructure.formats import HEIF_EXTENSIONS
from src.infrastructure.photo_time import camera_metadata, read_photo_timestamps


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


def small_image(source, orientation=None):
    with Image.open(source) as image:
        if orientation:
            image.getexif()[274] = orientation
        image.thumbnail((110, 110))
        raw = ImageOps.exif_transpose(image).convert("RGBA")
        raw.thumbnail((110, 90))
        return QImage(
            raw.tobytes(), raw.width, raw.height, QImage.Format.Format_RGBA8888
        ).copy()


def thumbnail_image(path, info):
    if path.suffix.lower() in HEIF_EXTENSIONS:
        reader = QImageReader(str(path))
        reader.setAutoTransform(True)
        aspect = Qt.AspectRatioMode.KeepAspectRatio
        if reader.size().isValid():
            reader.setScaledSize(reader.size().scaled(110, 110, aspect))
            image = reader.read()
            if not image.isNull():
                return image.scaled(
                    110, 90, aspect, Qt.TransformationMode.SmoothTransformation
                )
    if info:
        fallback = "JpgFromRaw" if path.suffix.lower() == ".rw2" else "PreviewImage"
        for name in ("ThumbnailImage", fallback):
            if name == fallback:
                info = camera_metadata([path], image_tag=fallback).get(path, {})
            encoded = info.get(name, "")
            if not encoded.startswith("base64:"):
                continue
            try:
                return small_image(
                    io.BytesIO(base64.b64decode(encoded[7:])), info.get("Orientation")
                )
            except (ValueError, OSError):
                continue
    return small_image(path)


class Thumbnail(QRunnable):
    def __init__(self, path):
        super().__init__()
        self.path = path
        self.loaded = Loaded()

    def run(self):
        picture = QImage()
        text = ""
        try:
            info = camera_metadata([self.path], image_tag="ThumbnailImage").get(
                self.path, {}
            )
            t = read_photo_timestamps(
                self.path, external=info if "DateTimeOriginal" in info else None
            )
            text = (
                f"拍摄 {t.taken_at or '—'} · 修改 {t.modified_at}"
                f" · 创建 {t.created_at or '—'}"
            )
            picture = thumbnail_image(self.path, info)
        except Exception:
            text += "  无法读取缩略图"
        self.loaded.ready.emit(self.path, picture, text)
