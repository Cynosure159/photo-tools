from __future__ import annotations

import ctypes
import json
import os
import platform
import shutil
import subprocess
import tempfile
from ctypes import wintypes
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image

from src.infrastructure.formats import CAMERA, EXIF_WRITABLE_EXTENSIONS, FORMATS
from src.infrastructure.jpeg import FORMAT, edit_jpeg


@dataclass(frozen=True)
class PhotoTimestamps:
    created_at: datetime | None
    modified_at: datetime | None
    taken_at: datetime | None
    image_at: datetime | None = None
    digitized_at: datetime | None = None
    error: str = ""
    camera: str = ""


def _set_windows_creation_time(path: Path, value: int) -> None:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create_file = kernel32.CreateFileW
    create_file.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    create_file.restype = wintypes.HANDLE

    set_file_time = kernel32.SetFileTime
    set_file_time.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
    ]
    set_file_time.restype = wintypes.BOOL

    close_handle = kernel32.CloseHandle
    close_handle.argtypes = [wintypes.HANDLE]
    close_handle.restype = wintypes.BOOL

    file_handle = create_file(
        str(path),
        0x0100,
        0x00000001 | 0x00000002 | 0x00000004,
        None,
        3,
        0x02000000,
        None,
    )
    if file_handle == wintypes.HANDLE(-1).value:
        raise OSError(ctypes.get_last_error(), "无法打开文件以写入创建时间。")

    try:
        file_time = _filetime(value)
        if not set_file_time(file_handle, ctypes.byref(file_time), None, None):
            raise OSError(ctypes.get_last_error(), "写入创建时间失败。")
    finally:
        close_handle(file_handle)


def supports_created_time_write():
    return platform.system() == "Windows"


def supports_taken_time_write(path):
    return path.suffix.lower() in EXIF_WRITABLE_EXTENSIONS


def parse(value):
    if isinstance(value, bytes):
        value = value.decode("ascii", "replace")
    try:
        return datetime.strptime(value, FORMAT)
    except (ValueError, TypeError):
        return None


def read_photo_timestamps(path, exif=True, external=None):
    stat = path.stat()
    created = getattr(stat, "st_birthtime", None)
    attrs = (
        datetime.fromtimestamp(created) if created else None,
        datetime.fromtimestamp(stat.st_mtime),
    )
    if external:
        return PhotoTimestamps(
            *attrs,
            parse(external.get("DateTimeOriginal")),
            camera=camera_name(external.get("Model"), external.get("SerialNumber")),
        )
    if not exif:
        return PhotoTimestamps(*attrs, None)
    try:
        with Image.open(path) as image:
            info = image.getexif()
            sub = info.get_ifd(34665)
            return PhotoTimestamps(
                *attrs,
                parse(sub.get(36867)),
                parse(info.get(306)),
                parse(sub.get(36868)),
                camera=camera_name(info.get(272), sub.get(42033)),
            )
    except Exception as exc:
        return PhotoTimestamps(*attrs, None, error=str(exc))


def _filetime(ticks):
    return wintypes.FILETIME(ticks & 0xFFFFFFFF, ticks >> 32)


def _datetime_to_filetime(value):
    utc = value.astimezone(timezone.utc)
    delta = utc - datetime(1601, 1, 1, tzinfo=timezone.utc)
    return _filetime(delta // timedelta(microseconds=1) * 10)


def set_created_time(path, value):
    if not supports_created_time_write():
        raise OSError("本平台创建时间只读")
    ft = _datetime_to_filetime(value)
    _set_windows_creation_time(path, ft.dwHighDateTime << 32 | ft.dwLowDateTime)


def _mac_birth(path, stamp=None):
    libc = ctypes.CDLL(None, use_errno=True)
    attrs = (ctypes.c_uint32 * 6)(5, 0x200)
    if stamp is None:
        output = ctypes.create_string_buffer(20)
        error = libc.getattrlist(os.fsencode(path), attrs, output, 20, 0)
        stamp = output.raw[4:]
    else:
        error = libc.setattrlist(os.fsencode(path), attrs, stamp, 16, 0)
    if error:
        raise OSError(ctypes.get_errno(), "无法保留创建时间，请输出到副本")
    return stamp


def birth(path):
    if platform.system() == "Darwin":
        return _mac_birth(path)
    if supports_created_time_write():
        return path.stat().st_birthtime_ns // 100 + 116444736000000000


def restore_birth(path, stamp):
    if stamp is None or stamp == birth(path):
        return
    if supports_created_time_write():
        _set_windows_creation_time(path, stamp)
    else:
        _mac_birth(path, stamp)
    if birth(path) != stamp:
        raise OSError("无法保留创建时间，请使用副本")


def set_modified_time(path, value):
    old = path.stat()
    stamp = birth(path)
    os.utime(path, (old.st_atime, value.timestamp()))
    try:
        restore_birth(path, stamp)
    except OSError:
        os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
        raise


def write_photo(path, target, changes):
    original = path.stat()
    if target == path and not original.st_mode & 0o222:
        raise PermissionError("文件只读，请输出到副本")
    stamp = birth(path) if target == path else None
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        dir=target.parent, suffix=target.suffix, delete=False
    ) as stream:
        temp = Path(stream.name)
    try:
        if changes:
            temp.write_bytes(edit_jpeg(path.read_bytes(), changes))
            actual = read_photo_timestamps(temp)
            if any(getattr(actual, k + "_at") != v for k, v in changes.items()):
                raise OSError("EXIF 回读不一致")
        else:
            shutil.copyfile(path, temp)
        if platform.system() == "Darwin":
            libc = ctypes.CDLL(None, use_errno=True)
            # COPYFILE_ACL | COPYFILE_STAT | COPYFILE_XATTR
            if libc.copyfile(os.fsencode(path), os.fsencode(temp), None, 7):
                raise OSError(ctypes.get_errno(), "无法保存文件属性，请使用副本")
        shutil.copystat(path, temp)
        restore_birth(temp, stamp)
        check = temp.stat()
        if (
            original.st_mtime_ns != check.st_mtime_ns
            or original.st_mode != check.st_mode
        ):
            raise OSError("无法保留修改时间或权限")
        if target == path:
            os.replace(temp, path)
        else:
            os.link(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def camera_name(model, serial):
    return " ".join(str(x).strip() for x in (model, serial) if x) if serial else ""


def camera_metadata(paths, progress=None, *, thumbnail=False):
    candidates = [p for p in paths if FORMATS.get(p.suffix.lower()) == CAMERA]
    result = {}
    if not candidates or not (tool := shutil.which("exiftool")):
        return result
    for i in range(0, len(candidates), 32):
        if progress:
            progress.scan(i, "读取相机信息")
        chunk = candidates[i : i + 32]
        extra = []
        if thumbnail:
            extra = ["-b", "-ThumbnailImage", "-Orientation#"]
            if any(p.suffix.lower() in (".nef", ".dng") for p in chunk):
                extra.append("-PreviewImage")
        try:
            cmd = [
                tool,
                "-json",
                "-DateTimeOriginal",
                "-Model",
                "-SerialNumber",
                *extra,
                *map(str, chunk),
            ]
            proc = subprocess.run(
                cmd, capture_output=True, timeout=5 if thumbnail else 30
            )
            for item in json.loads(proc.stdout):
                if thumbnail or any(
                    k in item for k in ("Model", "SerialNumber", "DateTimeOriginal")
                ):
                    result[Path(item["SourceFile"])] = item
        except (OSError, ValueError, subprocess.TimeoutExpired):
            continue
    return result
