"""Build standalone Windows executable (RobloxCoordsReader.exe) with PyInstaller."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent
ASSETS_DIR = ROOT / "assets"
BUILD_DIR = ROOT / "build"
ICON_PNG = ASSETS_DIR / "minimap-icon.png"
ICON_ICO = BUILD_DIR / "minimap-icon.ico"

EXCLUDES = [
    # Heavy unused PySide6 modules
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtQuick",
    "PySide6.QtQml",
    "PySide6.QtQuick3D",
    "PySide6.QtQuickWidgets",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DAnimation",
    "PySide6.Qt3DExtras",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtGraphs",
    "PySide6.QtDesigner",
    "PySide6.QtHelp",
    "PySide6.QtSql",
    "PySide6.QtTest",
    "PySide6.QtBluetooth",
    "PySide6.QtNfc",
    "PySide6.QtPositioning",
    "PySide6.QtLocation",
    "PySide6.QtSensors",
    "PySide6.QtSerialPort",
    "PySide6.QtNetwork",
    "PySide6.QtNetworkAuth",
    "PySide6.QtWebChannel",
    "PySide6.QtWebSockets",
    "PySide6.QtRemoteObjects",
    "PySide6.QtScxml",
    "PySide6.QtStateMachine",
    "PySide6.QtTextToSpeech",
    "PySide6.QtVirtualKeyboard",
    "PySide6.QtSpatialAudio",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtSvg",
    "PySide6.QtSvgWidgets",
    "PySide6.QtPrintSupport",
    # Unused third-party / stdlib packages
    "tkinter",
    "matplotlib",
    "scipy",
    "pandas",
    "playwright",
    "discord",
    "customtkinter",
    "fitz",
    "pymupdf",
    "pypdf",
    "openpyxl",
    "reportlab",
    "xlwt",
    "shapely",
    "pyclipper",
    "rapidocr_onnxruntime",
    "onnxruntime",
    "pytesseract",
    "keyboard",
    "pynput",
    "aiohttp",
    "requests",
    "urllib3",
    "cryptography",
    "PIL",
    "yaml",
]


def make_ico(src_png: Path, dst_ico: Path) -> None:
    dst_ico.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(src_png) as img:
        rgba = img.convert("RGBA")
        # Pad to square if needed so icon isn't stretched
        w, h = rgba.size
        if w != h:
            side = max(w, h)
            canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
            canvas.paste(rgba, ((side - w) // 2, (side - h) // 2))
            rgba = canvas
        rgba.save(
            dst_ico,
            format="ICO",
            sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
        )


def main() -> int:
    if not ICON_PNG.exists():
        print(f"Icon source not found: {ICON_PNG}", file=sys.stderr)
        return 1

    make_ico(ICON_PNG, ICON_ICO)
    print(f"Generated icon: {ICON_ICO}")

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--onefile",
        "--windowed",
        "--noconfirm",
        "--clean",
        "--name",
        "RobloxCoordsReader",
        "--icon",
        str(ICON_ICO),
        "--specpath",
        str(BUILD_DIR),
        "--add-data",
        f"{ICON_PNG};assets",
        "--collect-submodules",
        "winrt",
        "--hidden-import",
        "winrt.windows.foundation",
        "--hidden-import",
        "winrt.windows.foundation.collections",
        "--hidden-import",
        "winrt.windows.globalization",
        "--hidden-import",
        "winrt.windows.graphics.imaging",
        "--hidden-import",
        "winrt.windows.media.ocr",
        "--hidden-import",
        "winrt.windows.storage.streams",
    ]

    for mod in EXCLUDES:
        cmd.extend(["--exclude-module", mod])

    cmd.append(str(ROOT / "main.py"))

    print("Running PyInstaller...")
    return subprocess.call(cmd, cwd=str(ROOT))


if __name__ == "__main__":
    raise SystemExit(main())
