"""Transparent always-on-top realtime 'Minimap' overlay with Win32 click-through toggle."""

from __future__ import annotations

import ctypes
import math
from typing import List, Optional

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QMouseEvent, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from src.config import MinimapConfig
from src.render_opt import ELEVATION_LUT, NUM_COLOR_BINS, SPEED_LUT, decimate_points, lod_limits
from src.route_store import RoutePoint, RouteSession
from src.waypoint_store import Waypoint

user32 = ctypes.windll.user32
GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOZORDER = 0x0004
SWP_FRAMECHANGED = 0x0020


class MinimapOverlay(QWidget):
    """
    Realtime floating Minimap HUD that overlays on top of Roblox.

    - Locked mode: click-through (`WS_EX_TRANSPARENT`), mouse clicks pass directly to Roblox.
    - Unlocked mode: drag anywhere on the minimap to move, drag bottom-right corner to resize.
    """

    geometry_changed = Signal(int, int, int, int)

    def __init__(self, cfg: MinimapConfig, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._active_route: Optional[RouteSession] = None
        self._compare_routes: List[RouteSession] = []
        self._waypoints: List[Waypoint] = []
        self._opt_mode: str = "balanced"
        self._last_coord: Optional[RoutePoint] = None
        self._roblox_active: bool = False
        self._status_text: str = "Waiting"

        self._dragging = False
        self._resizing = False
        self._drag_offset = QPoint()

        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setMinimumSize(160, 160)
        self.setGeometry(cfg.x, cfg.y, cfg.width, cfg.height)

    def apply_config(self, cfg: MinimapConfig) -> None:
        self._cfg = cfg
        if self.x() != cfg.x or self.y() != cfg.y or self.width() != cfg.width or self.height() != cfg.height:
            self.setGeometry(cfg.x, cfg.y, cfg.width, cfg.height)
        self._apply_click_through(cfg.locked)
        self._sync_visibility()
        self.update()

    def set_locked(self, locked: bool) -> None:
        self._cfg.locked = locked
        self._apply_click_through(locked)
        self._sync_visibility()
        self.update()

    def set_roblox_active(self, active: bool, status_text: str = "") -> None:
        changed = (active != self._roblox_active) or (status_text != self._status_text)
        self._roblox_active = active
        if status_text:
            self._status_text = status_text
        if changed:
            self._sync_visibility()
            self.update()

    def set_routes(self, active: Optional[RouteSession], comparisons: List[RouteSession]) -> None:
        self._active_route = active
        self._compare_routes = comparisons
        if active and active.points:
            self._last_coord = active.points[-1]
        self.update()

    def set_waypoints(self, waypoints: List[Waypoint]) -> None:
        self._waypoints = waypoints
        self.update()

    def set_optimization_mode(self, mode: str) -> None:
        self._opt_mode = mode
        self.update()

    def _sync_visibility(self) -> None:
        if not self._cfg.enabled:
            if self.isVisible():
                self.hide()
            return
        # Always show when unlocked so user can drag/resize it even outside Roblox
        should_show = (not self._cfg.only_when_roblox_active) or self._roblox_active or (not self._cfg.locked)
        if should_show and not self.isVisible():
            self.show()
            self._apply_click_through(self._cfg.locked)
        elif not should_show and self.isVisible():
            self.hide()

    def _apply_click_through(self, locked: bool) -> None:
        try:
            hwnd = int(self.winId())
            if not hwnd:
                return
            ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            if locked:
                new_ex = ex | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW
            else:
                new_ex = (ex | WS_EX_LAYERED | WS_EX_TOOLWINDOW) & ~WS_EX_TRANSPARENT
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_ex)
            user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED)
        except Exception:
            pass

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._apply_click_through(self._cfg.locked)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if self._cfg.locked or event.button() != Qt.MouseButton.LeftButton:
            return
        pos = event.position()
        if pos.x() >= self.width() - 22 and pos.y() >= self.height() - 22:
            self._resizing = True
        else:
            self._dragging = True
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._cfg.locked:
            return
        if self._resizing:
            p = event.position()
            nw = max(160, min(700, int(p.x()) + 8))
            nh = max(160, min(700, int(p.y()) + 8))
            self.resize(nw, nh)
            self._cfg.width, self._cfg.height = nw, nh
            self.geometry_changed.emit(self.x(), self.y(), nw, nh)
        elif self._dragging:
            target = event.globalPosition().toPoint() - self._drag_offset
            self.move(target)
            self._cfg.x, self._cfg.y = target.x(), target.y()
            self.geometry_changed.emit(target.x(), target.y(), self.width(), self.height())

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._dragging = False
        self._resizing = False

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        w, h = self.width(), self.height()
        alpha_bg = int(max(0.2, min(1.0, self._cfg.opacity)) * 225)
        border_col = QColor("#F59E0B") if not self._cfg.locked else QColor(56, 189, 248, 175)

        # Rounded tactical HUD panel
        p.setPen(QPen(border_col, 2.0 if not self._cfg.locked else 1.4))
        p.setBrush(QColor(11, 15, 23, alpha_bg))
        p.drawRoundedRect(QRectF(1, 1, w - 2, h - 2), 12, 12)

        header_h = 24
        footer_h = 26 if self._cfg.show_coords else 8
        map_rect = QRectF(8, header_h + 2, w - 16, h - header_h - footer_h - 6)

        # Header badge
        p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        if not self._cfg.locked:
            p.setPen(QColor("#FBBF24"))
            p.drawText(10, 16, "MINIMAP · UNLOCKED (Drag/Resize)")
        else:
            p.setPen(QColor("#38BDF8"))
            p.drawText(10, 16, "MINIMAP")
            p.setPen(QColor("#94A3B8"))
            p.setFont(QFont("Consolas", 7))
            p.drawText(QRectF(0, 4, w - 10, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "Ctrl+Shift+L")

        # Clip to map viewport
        p.save()
        p.setClipRect(map_rect)

        _, max_mm_pts, _, enable_aa_large = lod_limits(self._opt_mode)
        raw_pts = self._get_display_points()
        pts = decimate_points(raw_pts, max_mm_pts) if max_mm_pts > 0 else raw_pts
        compare_list = [r for r in self._compare_routes if r.visible and r.points]
        vis_wps = [wp for wp in self._waypoints if wp.visible]

        if not enable_aa_large and len(raw_pts) >= 1000:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, False)

        # Compute center and scale
        cx, cz, scale = self._compute_transform(map_rect, pts, compare_list, vis_wps)

        mcx, mcz = map_rect.center().x(), map_rect.center().y()

        def w2s(wx: float, wz: float) -> QPointF:
            return QPointF(mcx + (wx - cx) * scale, mcz + (wz - cz) * scale)

        if self._cfg.show_grid:
            self._draw_mini_grid(p, map_rect, cx, cz, scale)

        p.setBrush(Qt.BrushStyle.NoBrush)

        # Comparison ghost routes (single QPainterPath per route)
        for r in compare_list:
            cpts = decimate_points(r.points, max_mm_pts) if max_mm_pts > 0 else r.points
            path = QPainterPath()
            if cpts:
                path.moveTo(w2s(cpts[0].x, cpts[0].z))
                for i in range(1, len(cpts)):
                    sp = w2s(cpts[i].x, cpts[i].z)
                    if cpts[i].is_teleport:
                        path.moveTo(sp)
                    else:
                        path.lineTo(sp)
            c = QColor(r.color)
            c.setAlpha(135)
            p.setPen(QPen(c, 1.5))
            p.drawPath(path)

        # Active route trail (color-binned QPainterPath batching)
        if pts:
            spts = [QPointF(mcx + (pt.x - cx) * scale, mcz + (pt.z - cz) * scale) for pt in pts]
            tp_path = QPainterPath()

            if self._cfg.color_mode == "solid":
                path = QPainterPath()
                path.moveTo(spts[0])
                for i in range(1, len(spts)):
                    if pts[i].is_teleport:
                        tp_path.moveTo(spts[i - 1])
                        tp_path.lineTo(spts[i])
                        path.moveTo(spts[i])
                    else:
                        path.lineTo(spts[i])
                p.setPen(QPen(QColor("#00E5FF"), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawPath(path)
            else:
                ys = [pt.y for pt in pts]
                spds = [pt.speed for pt in pts]
                y_min, y_max = min(ys), max(ys)
                s_max = max(20.0, max(spds) if spds else 20.0)
                bins: List[Optional[QPainterPath]] = [None] * NUM_COLOR_BINS
                lut = ELEVATION_LUT if self._cfg.color_mode == "elevation" else SPEED_LUT
                vmin, vmax = (y_min, y_max) if self._cfg.color_mode == "elevation" else (0.0, s_max)
                inv_span = (NUM_COLOR_BINS - 1) / max(1e-4, vmax - vmin)
                max_bin = NUM_COLOR_BINS - 1

                for i in range(1, len(spts)):
                    if pts[i].is_teleport:
                        tp_path.moveTo(spts[i - 1])
                        tp_path.lineTo(spts[i])
                        continue
                    val = ((pts[i - 1].y + pts[i].y) * 0.5) if self._cfg.color_mode == "elevation" else pts[i].speed
                    b_idx = int((val - vmin) * inv_span)
                    if b_idx < 0:
                        b_idx = 0
                    elif b_idx > max_bin:
                        b_idx = max_bin
                    bp = bins[b_idx]
                    if bp is None:
                        bp = QPainterPath()
                        bins[b_idx] = bp
                    bp.moveTo(spts[i - 1])
                    bp.lineTo(spts[i])

                for b_idx, bp in enumerate(bins):
                    if bp is not None:
                        p.setPen(QPen(lut[b_idx], 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                        p.drawPath(bp)

            if not tp_path.isEmpty():
                p.setPen(QPen(QColor(244, 114, 182, 130), 1.2, Qt.PenStyle.DashLine))
                p.drawPath(tp_path)

            # Start dot
            p.setPen(QPen(QColor("#0F172A"), 1.0))
            p.setBrush(QColor("#22C55E"))
            p.drawEllipse(spts[0], 3.5, 3.5)

            # Live player marker + heading arrow
            cur = spts[-1]
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 229, 255, 65))
            p.drawEllipse(cur, 9.5, 9.5)

            angle = self._heading_angle(raw_pts)
            if angle is not None:
                size = 7.5
                tip = QPointF(cur.x() + math.cos(angle) * size, cur.y() + math.sin(angle) * size)
                left = QPointF(cur.x() + math.cos(angle + 2.45) * 5.8, cur.y() + math.sin(angle + 2.45) * 5.8)
                right = QPointF(cur.x() + math.cos(angle - 2.45) * 5.8, cur.y() + math.sin(angle - 2.45) * 5.8)
                p.setPen(QPen(QColor("#FFFFFF"), 1.2))
                p.setBrush(QColor("#00E5FF"))
                p.drawPolygon(QPolygonF([tip, left, cur, right]))
            else:
                p.setPen(QPen(QColor("#FFFFFF"), 1.5))
                p.setBrush(QColor("#00E5FF"))
                p.drawEllipse(cur, 4.5, 4.5)
        elif not vis_wps:
            p.setPen(QColor("#64748B"))
            p.setFont(QFont("Segoe UI", 9))
            p.drawText(map_rect, Qt.AlignmentFlag.AlignCenter, "Waiting for\ncoordinates...")

        # Draw Waypoints on Minimap
        if vis_wps:
            p.setFont(QFont("Segoe UI", 7, QFont.Weight.Bold))
            for wp in vis_wps:
                sp = w2s(wp.x, wp.z)
                col = QColor(wp.color)
                r = 4.5
                diamond = QPolygonF([
                    QPointF(sp.x(), sp.y() - r),
                    QPointF(sp.x() + r, sp.y()),
                    QPointF(sp.x(), sp.y() + r),
                    QPointF(sp.x() - r, sp.y()),
                ])
                p.setPen(QPen(QColor("#0F172A"), 1.4))
                p.setBrush(col)
                p.drawPolygon(diamond)
                p.setPen(QColor("#F8FAFC"))
                p.drawText(int(sp.x() + 7), int(sp.y() + 3), wp.name[:16])

        p.restore()

        # Footer coordinate telemetry
        if self._cfg.show_coords:
            p.setFont(QFont("Consolas", 8))
            p.setPen(QColor("#E2E8F0"))
            if pts:
                lp = pts[-1]
                txt = f"X:{lp.x:.1f}  Y:{lp.y:.1f}  Z:{lp.z:.1f}  ({lp.speed:.0f} s/s)"
            else:
                txt = self._status_text
            p.drawText(QRectF(8, h - footer_h, w - 16, footer_h - 2), Qt.AlignmentFlag.AlignVCenter, txt)

        # Resize grip indicator when unlocked
        if not self._cfg.locked:
            p.setPen(QPen(QColor("#FBBF24"), 1.6))
            for d in (6, 11, 16):
                p.drawLine(w - d, h - 4, w - 4, h - d)

    def _get_display_points(self) -> List[RoutePoint]:
        if self._active_route is None or not self._active_route.points:
            return []
        pts = self._active_route.points
        if self._cfg.show_trail_only and pts:
            cutoff = pts[-1].t - max(5.0, float(self._cfg.trail_seconds))
            return [pt for pt in pts if pt.t >= cutoff]
        return pts

    def _compute_transform(
        self,
        rect: QRectF,
        pts: List[RoutePoint],
        compare_list: List[RouteSession],
        vis_wps: Optional[List[Waypoint]] = None,
    ) -> tuple[float, float, float]:
        vis_wps = vis_wps or []
        if not pts and not compare_list and not vis_wps:
            return 0.0, 0.0, 2.0

        if not self._cfg.auto_fit and pts:
            scale = max(0.05, min(25.0, float(self._cfg.zoom) * 2.0))
            if self._cfg.follow_player:
                return pts[-1].x, pts[-1].z, scale
            xs = [p.x for p in pts]
            zs = [p.z for p in pts]
            return (min(xs) + max(xs)) * 0.5, (min(zs) + max(zs)) * 0.5, scale

        xs = [p.x for p in pts] + [p.x for r in compare_list for p in r.points] + [w.x for w in vis_wps]
        zs = [p.z for p in pts] + [p.z for r in compare_list for p in r.points] + [w.z for w in vis_wps]
        cx = (min(xs) + max(xs)) * 0.5
        cz = (min(zs) + max(zs)) * 0.5
        span_x = max(16.0, max(xs) - min(xs))
        span_z = max(16.0, max(zs) - min(zs))
        scale = min((rect.width() - 24) / span_x, (rect.height() - 24) / span_z)
        return cx, cz, max(0.02, min(20.0, scale))

    @staticmethod
    def _draw_mini_grid(p: QPainter, rect: QRectF, cx: float, cz: float, scale: float) -> None:
        raw_step = 48.0 / max(0.01, scale)
        exp = math.floor(math.log10(max(1e-3, raw_step)))
        base = 10.0 ** exp
        frac = raw_step / base
        step = (1.0 if frac <= 1.5 else (2.0 if frac <= 3.5 else (5.0 if frac <= 7.0 else 10.0))) * base

        wx0 = cx - (rect.width() * 0.5) / scale
        wx1 = cx + (rect.width() * 0.5) / scale
        wz0 = cz - (rect.height() * 0.5) / scale
        wz1 = cz + (rect.height() * 0.5) / scale

        p.setPen(QPen(QColor(51, 65, 85, 95), 1.0))
        x = math.floor(wx0 / step) * step
        for _ in range(40):
            if x > wx1:
                break
            sx = rect.center().x() + (x - cx) * scale
            p.drawLine(QPointF(sx, rect.top()), QPointF(sx, rect.bottom()))
            x += step

        z = math.floor(wz0 / step) * step
        for _ in range(40):
            if z > wz1:
                break
            sy = rect.center().y() + (z - cz) * scale
            p.drawLine(QPointF(rect.left(), sy), QPointF(rect.right(), sy))
            z += step

    @staticmethod
    def _heading_angle(pts: List[RoutePoint]) -> Optional[float]:
        if len(pts) < 2:
            return None
        last = pts[-1]
        for i in range(len(pts) - 2, max(-1, len(pts) - 8), -1):
            dx = last.x - pts[i].x
            dz = last.z - pts[i].z
            if math.hypot(dx, dz) >= 0.4:
                return math.atan2(dz, dx)
        return None
