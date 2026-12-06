"""Entry point for Roblox Coords Reader."""

from __future__ import annotations

import sys

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from src.config import RESOURCE_DIR
from src.main_window import MainWindow
from src.window_monitor import enable_dpi_awareness


def main() -> int:
    enable_dpi_awareness()
    app = QApplication(sys.argv)
    app.setApplicationName("Roblox Coords Reader")
    app.setOrganizationName("RobloxCoordsReader")

    icon_path = RESOURCE_DIR / "assets" / "minimap-icon.png"
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))

    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
