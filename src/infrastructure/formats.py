from dataclasses import dataclass


@dataclass(frozen=True)
class Capability:
    metadata: str
    thumbnail: str
    write_exif: bool = False
    match: bool = True
    file_time: bool = True


JPEG = Capability("Pillow", "Pillow", True)
IMAGE = Capability("Pillow", "Pillow")
HEIF_EXTENSIONS = (".heic", ".heif")
CAMERA = Capability(
    "ExifTool 或 Pillow 按文件尝试", "ExifTool 内嵌预览、Qt HEIF 或 Pillow"
)
FORMATS = {
    **dict.fromkeys((".jpg", ".jpeg"), JPEG),
    **dict.fromkeys((".tif", ".tiff", ".png"), IMAGE),
    **dict.fromkeys(
        (
            *HEIF_EXTENSIONS,
            ".raw",
            ".arw",
            ".cr2",
            ".cr3",
            ".nef",
            ".dng",
            ".raf",
            ".orf",
            ".rw2",
        ),
        CAMERA,
    ),
}
SUPPORTED_PHOTO_EXTENSIONS = {k for k, v in FORMATS.items() if v.match}
EXIF_WRITABLE_EXTENSIONS = {k for k, v in FORMATS.items() if v.write_exif}


def is_supported_photo(path):
    return path.suffix.lower() in SUPPORTED_PHOTO_EXTENSIONS


def file_filter():
    return (
        "照片 (" + " ".join("*" + x for x in sorted(SUPPORTED_PHOTO_EXTENSIONS)) + ")"
    )
