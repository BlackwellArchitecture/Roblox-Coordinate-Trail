"""Entry point for Roblox Coords Reader."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from src.main_window import MainWindow
from src.window_monitor import enable_dpi_awareness


def main() -> int:
    enable_dpi_awareness()
    app = QApplication(sys.argv)
    app.setApplicationName("Roblox Coords Reader")
    app.setOrganizationName("RobloxCoordsReader")

    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
