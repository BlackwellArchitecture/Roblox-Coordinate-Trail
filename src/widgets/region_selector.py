"""Full-screen snipping overlay to pick a custom OCR region with live OCR verification."""

from __future__ import annotations

from typing import Optional, Tuple

import cv2
import mss
import numpy as np
from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QKeyEvent, QMouseEvent, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from src.config import RegionRect
from src.coord_parser import parse_roblox_coords
from src.ocr_engine import OcrManager
from src.window_monitor import get_roblox_window_rect


class RegionSelectorOverlay(QWidget):
    """
    Captures the virtual desktop (all monitors), lets the user drag a rectangle around
    Roblox's `Player Replication Focus` coordinate line, and runs an immediate OCR check
    before confirming.
    """

    region_selected = Signal(RegionRect)
    cancelled = Signal()

    def __init__(self, initial_region: Optional[RegionRect] = None, ocr_pref: str = "auto", parent=None) -> None:
        super().__init__(parent)
        self._ocr_pref = ocr_pref
        self._initial_region = initial_region

        # Grab full virtual desktop via mss (physical pixel coordinates)
        with mss.mss() as sct:
            vmon = sct.monitors[0]
            self._virt_left = int(vmon["left"])
            self._virt_top = int(vmon["top"])
            self._virt_w = int(vmon["width"])
            self._virt_h = int(vmon["height"])
            raw = np.asarray(sct.grab(vmon))
            self._bgr = np.ascontiguousarray(raw[:, :, :3])

        rgb = np.ascontiguousarray(cv2.cvtColor(self._bgr, cv2.COLOR_BGR2RGB))
        qimg = QImage(rgb.data, self._virt_w, self._virt_h, self._virt_w * 3, QImage.Format.Format_RGB888).copy()
        self._pixmap = QPixmap.fromImage(qimg)

        self._roblox_rect = get_roblox_window_rect()

        # Selection state (in widget-local coordinates = physical pixels offset from virt_left/top)
        self._selecting = False
        self._start_pt = QPoint()
        self._end_pt = QPoint()
        self._selection = QRect()
        self._cursor_pt = QPoint(self._virt_w // 2, self._virt_h // 2)
        self._test_result_text = "Drag a TIGHT box over just the (x: ..., y: ..., z: ...) line for fastest (~6 ms) OCR."
        self._test_ok = False

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)

        # Match physical geometry across DPI scaling
        dpr = self.devicePixelRatioF() or 1.0
        self._dpr = dpr
        self.setGeometry(
            int(self._virt_left / dpr),
            int(self._virt_top / dpr),
            int(self._virt_w / dpr),
            int(self._virt_h / dpr),
        )

        if initial_region and initial_region.is_valid():
            m = initial_region.to_mss_dict(self._roblox_rect)
            self._selection = QRect(
                int((m["left"] - self._virt_left) / dpr),
                int((m["top"] - self._virt_top) / dpr),
                int(m["width"] / dpr),
                int(m["height"] / dpr),
            )

        # Floating control bar at top-center
        self._panel = QWidget(self)
        self._panel.setStyleSheet(
            "QWidget { background: rgba(15, 23, 42, 240); border: 1px solid #38BDF8; border-radius: 10px; color: #F1F5F9; }"
            "QLabel { border: none; background: transparent; }"
            "QCheckBox { border: none; background: transparent; color: #CBD5E1; font-size: 12px; }"
            "QPushButton { background: #1E293B; color: #F8FAFC; border: 1px solid #475569; border-radius: 6px; padding: 6px 14px; font-weight: 600; }"
            "QPushButton:hover { background: #334155; border-color: #38BDF8; }"
        )
        pv = QVBoxLayout(self._panel)
        pv.setContentsMargins(14, 10, 14, 10)
        pv.setSpacing(6)

        self._status_lbl = QLabel(self._test_result_text, self._panel)
        self._status_lbl.setFont(QFont("Consolas", 10))
        pv.addWidget(self._status_lbl)

        row = QHBoxLayout()
        self._rel_chk = QCheckBox("Anchor relative to Roblox window", self._panel)
        self._rel_chk.setChecked(bool(initial_region.relative_to_roblox) if initial_region else False)
        if self._roblox_rect is None:
            self._rel_chk.setEnabled(False)
            self._rel_chk.setToolTip("Open Roblox first to anchor relative to the Roblox window.")
        row.addWidget(self._rel_chk)

        row.addSpacing(12)
        self._confirm_btn = QPushButton("Confirm Region (Enter)", self._panel)
        self._confirm_btn.setStyleSheet(
            "QPushButton { background: #0284C7; color: #FFFFFF; border: none; border-radius: 6px; padding: 6px 16px; font-weight: 700; }"
            "QPushButton:hover { background: #0EA5E9; }"
        )
        self._confirm_btn.clicked.connect(self._confirm)
        row.addWidget(self._confirm_btn)

        self._cancel_btn = QPushButton("Cancel (Esc)", self._panel)
        self._cancel_btn.clicked.connect(self._cancel)
        row.addWidget(self._cancel_btn)
        pv.addLayout(row)

        self._panel.adjustSize()
        self._panel.move((self.width() - self._panel.width()) // 2, 22)

    def _to_phys_rect(self, logical_rect: QRect) -> Tuple[int, int, int, int]:
        r = logical_rect.normalized()
        x = int(round(r.left() * self._dpr))
        y = int(round(r.top() * self._dpr))
        w = int(round(r.width() * self._dpr))
        h = int(round(r.height() * self._dpr))
        x = max(0, min(self._virt_w - 2, x))
        y = max(0, min(self._virt_h - 2, y))
        w = max(2, min(self._virt_w - x, w))
        h = max(2, min(self._virt_h - y, h))
        return x, y, w, h

    def _run_instant_ocr_test(self) -> None:
        if self._selection.width() < 10 or self._selection.height() < 8:
            return
        px, py, pw, ph = self._to_phys_rect(self._selection)
        crop = self._bgr[py : py + ph, px : px + pw]
        if crop.size == 0:
            return
        try:
            mgr = OcrManager(self._ocr_pref)
            res = mgr.recognize(crop, scale=2.5, mode="raw")
            mgr.close()
            parsed = parse_roblox_coords(res.text)
            if parsed is not None:
                self._test_ok = True
                self._test_result_text = (
                    f"OCR OK ({res.latency_ms:.1f} ms)  ->  "
                    f"X: {parsed.x:.2f},  Y: {parsed.y:.2f},  Z: {parsed.z:.2f}"
                )
                self._status_lbl.setStyleSheet("color: #4ADE80; font-weight: 700;")
            else:
                self._test_ok = False
                snippet = res.text.strip().replace("\n", " | ")[:70] or "(no text detected)"
                self._test_result_text = f"No (x, y, z) matched yet — OCR saw: {snippet}"
                self._status_lbl.setStyleSheet("color: #FBBF24;")
        except Exception as exc:
            self._test_ok = False
            self._test_result_text = f"OCR test error: {exc}"
            self._status_lbl.setStyleSheet("color: #F87171;")

        self._status_lbl.setText(self._test_result_text)
        self._panel.adjustSize()
        self._panel.move((self.width() - self._panel.width()) // 2, 22)

    def _confirm(self) -> None:
        if self._selection.width() < 10 or self._selection.height() < 8:
            self._status_lbl.setText("Please drag a region at least 10x8 pixels first.")
            return
        px, py, pw, ph = self._to_phys_rect(self._selection)
        abs_left = self._virt_left + px
        abs_top = self._virt_top + py

        if self._rel_chk.isChecked() and self._roblox_rect is not None:
            rx, ry, _, _ = self._roblox_rect
            reg = RegionRect(
                left=abs_left - rx,
                top=abs_top - ry,
                width=pw,
                height=ph,
                relative_to_roblox=True,
            )
        else:
            reg = RegionRect(left=abs_left, top=abs_top, width=pw, height=ph, relative_to_roblox=False)

        self.region_selected.emit(reg)
        self.close()

    def _cancel(self) -> None:
        self.cancelled.emit()
        self.close()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self._cancel()
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._confirm()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pt = event.position().toPoint()
            if self._panel.geometry().contains(pt):
                return
            self._selecting = True
            self._start_pt = pt
            self._end_pt = pt
            self._selection = QRect(pt, pt)
            self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        self._cursor_pt = event.position().toPoint()
        if self._selecting:
            self._end_pt = self._cursor_pt
            self._selection = QRect(self._start_pt, self._end_pt).normalized()
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._selecting and event.button() == Qt.MouseButton.LeftButton:
            self._selecting = False
            self._selection = QRect(self._start_pt, event.position().toPoint()).normalized()
            self._run_instant_ocr_test()
            self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.drawPixmap(self.rect(), self._pixmap)

        # Dim entire desktop
        p.fillRect(self.rect(), QColor(2, 6, 23, 145))

        # Reveal selected box crisply
        sel = self._selection.normalized()
        if sel.width() >= 4 and sel.height() >= 4:
            px, py, pw, ph = self._to_phys_rect(sel)
            p.drawPixmap(sel, self._pixmap, QRect(px, py, pw, ph))

            border = QColor("#4ADE80") if self._test_ok else QColor("#38BDF8")
            p.setPen(QPen(border, 2.0))
            p.drawRect(sel)

            # Dimension tag
            tag = f"{pw} x {ph} px  ({self._virt_left + px}, {self._virt_top + py})"
            p.setFont(QFont("Consolas", 9, QFont.Weight.Bold))
            p.fillRect(sel.left(), max(0, sel.top() - 22), len(tag) * 7 + 12, 20, QColor(15, 23, 42, 220))
            p.setPen(border)
            p.drawText(sel.left() + 6, max(14, sel.top() - 7), tag)

        # 3x Magnifier Loupe near cursor while dragging
        if self._selecting:
            cx_phys = int(self._cursor_pt.x() * self._dpr)
            cy_phys = int(self._cursor_pt.y() * self._dpr)
            src = QRect(cx_phys - 28, cy_phys - 20, 56, 40)
            lx = self._cursor_pt.x() + 24
            ly = self._cursor_pt.y() + 24
            if lx + 170 > self.width():
                lx = self._cursor_pt.x() - 190
            if ly + 130 > self.height():
                ly = self._cursor_pt.y() - 145
            loupe = QRect(lx, ly, 168, 120)
            p.setPen(QPen(QColor("#38BDF8"), 2))
            p.drawPixmap(loupe, self._pixmap, src)
            p.drawRect(loupe)
            # Crosshair inside loupe
            p.setPen(QPen(QColor(255, 255, 255, 160), 1))
            p.drawLine(loupe.center().x(), loupe.top(), loupe.center().x(), loupe.bottom())
            p.drawLine(loupe.left(), loupe.center().y(), loupe.right(), loupe.center().y())
