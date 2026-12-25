from __future__ import annotations

import argparse
import os
import platform
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
APP_NAME = "photo-tools"
ENTRYPOINT = PROJECT_ROOT / "src" / "app" / "main.py"
DIST_DIR = PROJECT_ROOT / "dist"
BUILD_DIR = PROJECT_ROOT / "build"
PYINSTALLER_CONFIG_DIR = PROJECT_ROOT / ".pyinstaller"
ICONS_DIR = PROJECT_ROOT / "assets" / "icons"

SUPPORTED_TARGETS = {
    "macos": {"arm64", "x86_64"},
    "windows": {"x64"},
}


def detect_default_target() -> tuple[str, str]:
    system = platform.system()
    machine = platform.machine().lower()

    if system == "Darwin":
        if machine in {"arm64", "aarch64"}:
            return ("macos", "arm64")
        if machine in {"x86_64", "amd64"}:
            return ("macos", "x86_64")
    elif system == "Windows":
        return ("windows", "x64")

    raise RuntimeError(
        f"Unsupported host platform for app builds: {system} / {machine}"
    )


def parse_args() -> argparse.Namespace:
    default_platform, default_arch = detect_default_target()
    parser = argparse.ArgumentParser(
        description="Build photo-tools desktop application packages.",
    )
    parser.add_argument(
        "--platform",
        dest="target_platform",
        choices=sorted(SUPPORTED_TARGETS),
        default=default_platform,
        help="Target platform for the build output.",
    )
    parser.add_argument(
        "--arch",
        dest="target_arch",
        default=default_arch,
        help="Target architecture for the build output.",
    )
    return parser.parse_args()


def validate_target(target_platform: str, target_arch: str) -> None:
    supported_arches = SUPPORTED_TARGETS.get(target_platform)
    if supported_arches is None or target_arch not in supported_arches:
        raise RuntimeError(
            f"Unsupported build target: {target_platform}/{target_arch}. "
            f"Supported targets: {SUPPORTED_TARGETS}."
        )

    host_platform, _ = detect_default_target()
    if target_platform != host_platform:
        raise RuntimeError(
            "Cross-platform PyInstaller builds are not supported. "
            f"Host platform is {host_platform}, but target platform is "
            f"{target_platform}."
        )


def target_architecture_args(target_platform: str, target_arch: str) -> list[str]:
    if target_platform != "macos":
        return []
    return ["--target-architecture", target_arch]


def icon_args(target_platform: str) -> list[str]:
    icon_name = {
        "macos": "app-icon.icns",
        "windows": "app-icon.ico",
    }[target_platform]
    return ["--icon", str(ICONS_DIR / icon_name)]


def data_args() -> list[str]:
    source = ICONS_DIR / "app-icon.png"
    return ["--add-data", f"{source}{os.pathsep}assets/icons"]


def archive_macos_app(bundle: Path, unpack_dir: Path) -> Path:
    archive = bundle.with_suffix(".app.tar.gz")
    with tarfile.open(archive, "w:gz") as output:
        output.add(bundle, arcname=bundle.name)
    with tarfile.open(archive, "r:gz") as saved:
        saved.extractall(unpack_dir, filter="data")
    return unpack_dir / bundle.name / "Contents" / "MacOS" / APP_NAME


def main() -> int:
    args = parse_args()
    validate_target(args.target_platform, args.target_arch)

    environment = os.environ.copy()
    environment["PYINSTALLER_CONFIG_DIR"] = str(PYINSTALLER_CONFIG_DIR)
    build_dir = BUILD_DIR / f"{args.target_platform}-{args.target_arch}"
    dist_dir = DIST_DIR / f"{args.target_platform}-{args.target_arch}"

    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--windowed",
        "--name",
        APP_NAME,
        "--distpath",
        str(dist_dir),
        "--workpath",
        str(build_dir),
        *icon_args(args.target_platform),
        *data_args(),
        *target_architecture_args(args.target_platform, args.target_arch),
        str(ENTRYPOINT),
    ]
    completed = subprocess.run(
        command,
        cwd=PROJECT_ROOT,
        env=environment,
        check=False,
    )
    if completed.returncode:
        return completed.returncode
    environment["QT_QPA_PLATFORM"] = "offscreen"
    with tempfile.TemporaryDirectory() as folder:
        executable = (
            archive_macos_app(dist_dir / "photo-tools.app", Path(folder))
            if args.target_platform == "macos"
            else dist_dir / APP_NAME / "photo-tools.exe"
        )
        smoke = subprocess.run(
            [str(executable), "--smoke-test"], cwd=folder, env=environment, timeout=60
        )
    return smoke.returncode


if __name__ == "__main__":
    raise SystemExit(main())
