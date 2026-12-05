"""Interactive 2D top-down (X/Z) stud map viewer with pan, zoom, gradients, and multi-route overlay."""

from __future__ import annotations

import math
from typing import List, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QWheelEvent,
)
from PySide6.QtWidgets import QPushButton, QWidget

from src.color_utils import ELEVATION_STOPS, SPEED_STOPS
from src.render_opt import ELEVATION_LUT, NUM_COLOR_BINS, SPEED_LUT, decimate_points, lod_limits
from src.route_store import RoutePoint, RouteSession
from src.waypoint_store import Waypoint


def _nice_grid_step(studs_per_grid: float) -> float:
    if studs_per_grid <= 0:
        return 10.0
    exp = math.floor(math.log10(studs_per_grid))
    base = 10.0 ** exp
    frac = studs_per_grid / base
    if frac <= 1.5:
        return 1.0 * base
    if frac <= 3.5:
        return 2.0 * base
    if frac <= 7.0:
        return 5.0 * base
    return 10.0 * base


class Route2DView(QWidget):
    """High-FPS anti-aliased 2D top-down map (X right, Z down as in Roblox top-down)."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumSize(280, 220)

        self._active_route: Optional[RouteSession] = None
        self._compare_routes: List[RouteSession] = []
        self._waypoints: List[Waypoint] = []
        self._color_mode: str = "elevation"  # "elevation", "speed", "solid"
        self._opt_mode: str = "balanced"  # "off", "balanced", "max_fps"
        self._scrub_index: Optional[int] = None

        # Camera state: world center (cx, cz) in studs, scale in pixels per stud
        self._cx: float = 0.0
        self._cz: float = 0.0
        self._scale: float = 4.0
        self._auto_fit: bool = True

        self._dragging: bool = False
        self._last_mouse: QPointF = QPointF()
        self._hover_pos: Optional[QPointF] = None

        # Floating quick-fit button
        self._fit_btn = QPushButton("Fit View", self)
        self._fit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._fit_btn.setStyleSheet(
            "QPushButton { background: rgba(22, 27, 36, 210); color: #E2E8F0; "
            "border: 1px solid #334155; border-radius: 6px; padding: 4px 10px; font-size: 11px; }"
            "QPushButton:hover { background: rgba(38, 50, 68, 230); border-color: #38BDF8; }"
        )
        self._fit_btn.clicked.connect(self.fit_to_routes)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit_btn.adjustSize()
        self._fit_btn.move(self.width() - self._fit_btn.width() - 12, 12)

    def set_routes(self, active: Optional[RouteSession], comparisons: List[RouteSession]) -> None:
        self._active_route = active
        self._compare_routes = comparisons
        if self._auto_fit:
            self._compute_auto_fit()
        self.update()

    def set_waypoints(self, waypoints: List[Waypoint]) -> None:
        self._waypoints = waypoints
        if self._auto_fit and not self._visible_routes():
            self._compute_auto_fit()
        self.update()

    def set_optimization_mode(self, mode: str) -> None:
        self._opt_mode = mode
        self.update()

    def set_color_mode(self, mode: str) -> None:
        self._color_mode = mode
        self.update()

    def set_scrub_index(self, idx: Optional[int]) -> None:
        self._scrub_index = idx
        self.update()

    def fit_to_routes(self) -> None:
        self._auto_fit = True
        self._compute_auto_fit()
        self.update()

    def _visible_routes(self) -> List[Tuple[RouteSession, bool]]:
        out: List[Tuple[RouteSession, bool]] = []
        for r in self._compare_routes:
            if r.visible and r.points:
                out.append((r, False))
        if self._active_route is not None and self._active_route.visible and self._active_route.points:
            out.append((self._active_route, True))
        return out

    def _compute_auto_fit(self) -> None:
        routes = self._visible_routes()
        vis_wps = [w for w in self._waypoints if w.visible]
        if not routes and not vis_wps:
            self._cx, self._cz, self._scale = 0.0, 0.0, 4.0
            return
        xs = [p.x for r, _ in routes for p in r.points] + [w.x for w in vis_wps]
        zs = [p.z for r, _ in routes for p in r.points] + [w.z for w in vis_wps]
        min_x, max_x = min(xs), max(xs)
        min_z, max_z = min(zs), max(zs)
        self._cx = (min_x + max_x) * 0.5
        self._cz = (min_z + max_z) * 0.5
        span_x = max(12.0, max_x - min_x)
        span_z = max(12.0, max_z - min_z)
        pad = 64.0
        avail_w = max(60.0, self.width() - pad * 2)
        avail_h = max(60.0, self.height() - pad * 2)
        self._scale = max(0.02, min(80.0, min(avail_w / span_x, avail_h / span_z)))

    def _world_to_screen(self, wx: float, wz: float) -> QPointF:
        sx = self.width() * 0.5 + (wx - self._cx) * self._scale
        sy = self.height() * 0.5 + (wz - self._cz) * self._scale
        return QPointF(sx, sy)

    def _screen_to_world(self, sx: float, sy: float) -> Tuple[float, float]:
        wx = self._cx + (sx - self.width() * 0.5) / self._scale
        wz = self._cz + (sy - self.height() * 0.5) / self._scale
        return wx, wz

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton):
            self._dragging = True
            self._auto_fit = False
            self._last_mouse = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        self._hover_pos = event.position()
        if self._dragging:
            delta = event.position() - self._last_mouse
            self._last_mouse = event.position()
            self._cx -= delta.x() / self._scale
            self._cz -= delta.y() / self._scale
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._dragging:
            self._dragging = False
            self.setCursor(Qt.CursorShape.ArrowCursor)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        self.fit_to_routes()

    def leaveEvent(self, event) -> None:
        self._hover_pos = None
        self.update()

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y()
        if delta == 0:
            return
        self._auto_fit = False
        pos = event.position()
        wx_before, wz_before = self._screen_to_world(pos.x(), pos.y())
        factor = 1.16 if delta > 0 else (1.0 / 1.16)
        self._scale = max(0.015, min(160.0, self._scale * factor))
        wx_after, wz_after = self._screen_to_world(pos.x(), pos.y())
        self._cx += wx_before - wx_after
        self._cz += wz_before - wz_after
        self.update()

    def paintEvent(self, event) -> None:
        if self._auto_fit:
            self._compute_auto_fit()

        max_pts, _, enable_glow, enable_aa_large = lod_limits(self._opt_mode)
        routes = self._visible_routes()
        vis_wps = [wp for wp in self._waypoints if wp.visible]
        total_pts = sum(len(r.points) for r, _ in routes)

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, enable_aa_large or total_pts < 1000)

        w, h = self.width(), self.height()
        p.fillRect(0, 0, w, h, QColor("#0B0F17"))

        self._draw_grid(p, w, h)

        if not routes and not vis_wps:
            self._draw_empty_state(p, w, h)
            return

        if routes:
            # Fast global range scan
            y_min = float("inf")
            y_max = float("-inf")
            s_max = 20.0
            for r, _ in routes:
                for pt in r.points:
                    if pt.y < y_min:
                        y_min = pt.y
                    if pt.y > y_max:
                        y_max = pt.y
                    if pt.speed > s_max:
                        s_max = pt.speed
            s_min = 0.0

            multiple_routes = len(routes) > 1
            for route, is_active in routes:
                use_mode = "solid" if (multiple_routes and not is_active) else self._color_mode
                max_idx = self._scrub_index if (is_active and self._scrub_index is not None) else None
                self._draw_route(
                    p, route, is_active, use_mode, y_min, y_max, s_min, s_max, max_idx, max_pts, enable_glow
                )

            if self._color_mode in ("elevation", "speed"):
                vmin, vmax = (y_min, y_max) if self._color_mode == "elevation" else (s_min, s_max)
                self._draw_colorbar(p, w, h, vmin, vmax)

        if vis_wps:
            self._draw_waypoints(p, vis_wps)

        self._draw_scale_bar(p, w, h)
        self._draw_hover_hud(p, w, h, routes)

    def _draw_grid(self, p: QPainter, w: int, h: int) -> None:
        step = _nice_grid_step(75.0 / max(0.01, self._scale))
        wx0, wz0 = self._screen_to_world(0, 0)
        wx1, wz1 = self._screen_to_world(w, h)

        start_x = math.floor(wx0 / step) * step
        start_z = math.floor(wz0 / step) * step

        minor_pen = QPen(QColor(30, 41, 59, 130), 1.0)
        axis_pen = QPen(QColor(71, 85, 105, 190), 1.4)
        label_font = QFont("Consolas", 8)
        p.setFont(label_font)

        x = start_x
        guard = 0
        while x <= wx1 and guard < 200:
            sx = self._world_to_screen(x, 0).x()
            p.setPen(axis_pen if abs(x) < 1e-6 else minor_pen)
            p.drawLine(QPointF(sx, 0), QPointF(sx, h))
            p.setPen(QColor("#64748B"))
            p.drawText(int(sx) + 4, h - 8, f"{x:.0f}")
            x += step
            guard += 1

        z = start_z
        guard = 0
        while z <= wz1 and guard < 200:
            sy = self._world_to_screen(0, z).y()
            p.setPen(axis_pen if abs(z) < 1e-6 else minor_pen)
            p.drawLine(QPointF(0, sy), QPointF(w, sy))
            p.setPen(QColor("#64748B"))
            p.drawText(8, int(sy) - 4, f"{z:.0f}")
            z += step
            guard += 1

        # Top-left plane badge
        p.setPen(QColor("#94A3B8"))
        p.setFont(QFont("Segoe UI", 9, QFont.Weight.DemiBold))
        p.drawText(14, 24, "2D TOP-DOWN (X / Z STUDS)")

    def _draw_route(
        self,
        p: QPainter,
        route: RouteSession,
        is_active: bool,
        color_mode: str,
        y_min: float,
        y_max: float,
        s_min: float,
        s_max: float,
        max_idx: Optional[int],
        max_pts: int = 0,
        enable_glow: bool = False,
    ) -> None:
        raw_pts = route.points if max_idx is None else route.points[: max(1, min(len(route.points), max_idx + 1))]
        if not raw_pts:
            return

        pts = decimate_points(raw_pts, max_pts) if max_pts > 0 else raw_pts

        cx, cz, scale = self._cx, self._cz, self._scale
        hw, hh = self.width() * 0.5, self.height() * 0.5
        screen_pts = [QPointF(hw + (pt.x - cx) * scale, hh + (pt.z - cz) * scale) for pt in pts]
        line_w = 2.6 if is_active else 2.0
        alpha = 245 if is_active else 190

        tp_path = QPainterPath()

        # Optional glow under active route (batched into a single QPainterPath)
        if is_active and enable_glow and len(screen_pts) >= 2 and len(screen_pts) <= 1500:
            glow_path = QPainterPath()
            glow_path.moveTo(screen_pts[0])
            for i in range(1, len(screen_pts)):
                if pts[i].is_teleport:
                    glow_path.moveTo(screen_pts[i])
                else:
                    glow_path.lineTo(screen_pts[i])
            p.setPen(QPen(QColor(0, 229, 255, 32), 7.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(glow_path)

        p.setBrush(Qt.BrushStyle.NoBrush)

        if color_mode == "solid":
            path = QPainterPath()
            if screen_pts:
                path.moveTo(screen_pts[0])
                for i in range(1, len(screen_pts)):
                    if pts[i].is_teleport:
                        tp_path.moveTo(screen_pts[i - 1])
                        tp_path.lineTo(screen_pts[i])
                        path.moveTo(screen_pts[i])
                    else:
                        path.lineTo(screen_pts[i])
            col = QColor(route.color)
            col.setAlpha(alpha)
            p.setPen(QPen(col, line_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawPath(path)
        else:
            # Color-binned QPainterPath batching: at most 24 drawPath() calls even for 10,000+ points!
            bins: List[Optional[QPainterPath]] = [None] * NUM_COLOR_BINS
            lut = ELEVATION_LUT if color_mode == "elevation" else SPEED_LUT
            vmin, vmax = (y_min, y_max) if color_mode == "elevation" else (s_min, s_max)
            inv_span = (NUM_COLOR_BINS - 1) / max(1e-4, vmax - vmin)
            max_bin = NUM_COLOR_BINS - 1

            for i in range(1, len(screen_pts)):
                sa, sb = screen_pts[i - 1], screen_pts[i]
                if pts[i].is_teleport:
                    tp_path.moveTo(sa)
                    tp_path.lineTo(sb)
                    continue
                val = ((pts[i - 1].y + pts[i].y) * 0.5) if color_mode == "elevation" else pts[i].speed
                b_idx = int((val - vmin) * inv_span)
                if b_idx < 0:
                    b_idx = 0
                elif b_idx > max_bin:
                    b_idx = max_bin
                bp = bins[b_idx]
                if bp is None:
                    bp = QPainterPath()
                    bins[b_idx] = bp
                bp.moveTo(sa)
                bp.lineTo(sb)

            for b_idx, bp in enumerate(bins):
                if bp is not None:
                    p.setPen(QPen(lut[b_idx], line_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                    p.drawPath(bp)

        if not tp_path.isEmpty():
            p.setPen(QPen(QColor(244, 114, 182, 160), 1.4, Qt.PenStyle.DashLine))
            p.drawPath(tp_path)

        # Start marker (green circle)
        start_pt = screen_pts[0]
        p.setPen(QPen(QColor("#0F172A"), 1.5))
        p.setBrush(QColor("#22C55E"))
        p.drawEllipse(start_pt, 5.0 if is_active else 4.0, 5.0 if is_active else 4.0)

        # Current / End marker with directional heading arrow
        end_pt = screen_pts[-1]
        if is_active:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 229, 255, 55))
            p.drawEllipse(end_pt, 12.0, 12.0)

            angle = self._compute_heading(raw_pts)
            if angle is not None:
                self._draw_heading_arrow(p, end_pt, angle, QColor("#FFFFFF"), QColor("#00E5FF"))
            else:
                p.setPen(QPen(QColor("#FFFFFF"), 2.0))
                p.setBrush(QColor("#00E5FF"))
                p.drawEllipse(end_pt, 5.5, 5.5)
        else:
            p.setPen(QPen(QColor("#0F172A"), 1.5))
            p.setBrush(QColor(route.color))
            p.drawEllipse(end_pt, 4.5, 4.5)

    def _draw_waypoints(self, p: QPainter, waypoints: List[Waypoint]) -> None:
        p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        fm = p.fontMetrics()
        for wp in waypoints:
            sp = self._world_to_screen(wp.x, wp.z)
            col = QColor(wp.color)
            # Diamond pin marker
            r = 6.5
            diamond = QPolygonF([
                QPointF(sp.x(), sp.y() - r),
                QPointF(sp.x() + r, sp.y()),
                QPointF(sp.x(), sp.y() + r),
                QPointF(sp.x() - r, sp.y()),
            ])
            p.setPen(QPen(QColor("#0F172A"), 2.2))
            p.setBrush(col)
            p.drawPolygon(diamond)
            # Small outer ring for Persistent ("Stay") waypoints
            if wp.persistent:
                p.setPen(QPen(col, 1.3))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(sp, 9.5, 9.5)

            # Label pill
            label = wp.name
            tw = fm.horizontalAdvance(label) + 10
            box = QRectF(sp.x() + 10, sp.y() - 10, tw, 18)
            p.setPen(QPen(col, 1.0))
            p.setBrush(QColor(11, 15, 23, 215))
            p.drawRoundedRect(box, 4, 4)
            p.setPen(QColor("#F8FAFC"))
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, label)

    @staticmethod
    def _compute_heading(pts: List[RoutePoint]) -> Optional[float]:
        if len(pts) < 2:
            return None
        last = pts[-1]
        for i in range(len(pts) - 2, max(-1, len(pts) - 10), -1):
            dx = last.x - pts[i].x
            dz = last.z - pts[i].z
            if math.hypot(dx, dz) >= 0.4:
                return math.atan2(dz, dx)
        return None

    @staticmethod
    def _draw_heading_arrow(p: QPainter, center: QPointF, angle: float, stroke: QColor, fill: QColor) -> None:
        size = 9.0
        tip = QPointF(center.x() + math.cos(angle) * size, center.y() + math.sin(angle) * size)
        left = QPointF(
            center.x() + math.cos(angle + 2.45) * (size * 0.78),
            center.y() + math.sin(angle + 2.45) * (size * 0.78),
        )
        right = QPointF(
            center.x() + math.cos(angle - 2.45) * (size * 0.78),
            center.y() + math.sin(angle - 2.45) * (size * 0.78),
        )
        poly = QPolygonF([tip, left, center, right])
        p.setPen(QPen(stroke, 1.4))
        p.setBrush(fill)
        p.drawPolygon(poly)

    def _draw_scale_bar(self, p: QPainter, w: int, h: int) -> None:
        studs = _nice_grid_step(95.0 / max(0.01, self._scale))
        px = studs * self._scale
        x0 = 26.0
        y0 = h - 38.0
        pill = QRectF(x0 - 8, y0 - 20, max(px, 68.0) + 16, 30)
        p.setPen(QPen(QColor("#243044"), 1.0))
        p.setBrush(QColor(11, 15, 23, 225))
        p.drawRoundedRect(pill, 6, 6)

        p.setPen(QPen(QColor("#CBD5E1"), 2.0))
        p.drawLine(QPointF(x0, y0), QPointF(x0 + px, y0))
        p.drawLine(QPointF(x0, y0 - 4), QPointF(x0, y0 + 4))
        p.drawLine(QPointF(x0 + px, y0 - 4), QPointF(x0 + px, y0 + 4))
        p.setFont(QFont("Consolas", 8))
        p.setPen(QColor("#E2E8F0"))
        p.drawText(int(x0), int(y0 - 7), f"{studs:g} studs")

    def _draw_colorbar(self, p: QPainter, w: int, h: int, vmin: float, vmax: float) -> None:
        bar_w = 136
        bar_h = 10
        x0 = w - bar_w - 22
        y0 = h - 46
        pill = QRectF(x0 - 10, y0 - 18, bar_w + 20, 44)
        p.setPen(QPen(QColor("#243044"), 1.0))
        p.setBrush(QColor(11, 15, 23, 225))
        p.drawRoundedRect(pill, 6, 6)

        grad = QLinearGradient(x0, y0, x0 + bar_w, y0)
        stops = ELEVATION_STOPS if self._color_mode == "elevation" else SPEED_STOPS
        for pos, (r, g, b) in stops:
            grad.setColorAt(pos, QColor(r, g, b))
        p.setPen(QPen(QColor("#334155"), 1.0))
        p.setBrush(grad)
        p.drawRoundedRect(QRectF(x0, y0, bar_w, bar_h), 3, 3)

        p.setFont(QFont("Consolas", 8))
        p.setPen(QColor("#CBD5E1"))
        title = "Elevation Y (studs)" if self._color_mode == "elevation" else "Speed (studs/s)"
        p.drawText(int(x0), int(y0 - 5), title)
        p.drawText(int(x0), int(y0 + 21), f"{vmin:.1f}")
        max_txt = f"{vmax:.1f}"
        fm = p.fontMetrics()
        p.drawText(int(x0 + bar_w - fm.horizontalAdvance(max_txt)), int(y0 + 21), max_txt)

    def _draw_hover_hud(self, p: QPainter, w: int, h: int, routes: List[Tuple[RouteSession, bool]]) -> None:
        if self._hover_pos is None or self._dragging:
            return
        hx, hy = self._hover_pos.x(), self._hover_pos.y()
        wx, wz = self._screen_to_world(hx, hy)

        # Subtle crosshair
        p.setPen(QPen(QColor(148, 163, 184, 55), 1.0, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(hx, 0), QPointF(hx, h))
        p.drawLine(QPointF(0, hy), QPointF(w, hy))

        # Find nearest point within 14 px
        best_pt: Optional[RoutePoint] = None
        best_route_name = ""
        best_dist = 14.0
        for route, _ in routes:
            for pt in route.points:
                sp = self._world_to_screen(pt.x, pt.z)
                d = math.hypot(sp.x() - hx, sp.y() - hy)
                if d < best_dist:
                    best_dist = d
                    best_pt = pt
                    best_route_name = route.name

        if best_pt is not None:
            sp = self._world_to_screen(best_pt.x, best_pt.z)
            p.setPen(QPen(QColor("#FFFFFF"), 1.6))
            p.setBrush(QColor("#F59E0B"))
            p.drawEllipse(sp, 5.0, 5.0)
            info = (
                f"{best_route_name}  |  t={best_pt.t:.1f}s  |  "
                f"X: {best_pt.x:.2f}  Y: {best_pt.y:.2f}  Z: {best_pt.z:.2f}  |  "
                f"{best_pt.speed:.1f} studs/s"
            )
        else:
            info = f"Cursor  X: {wx:.2f}  Z: {wz:.2f} studs"

        p.setFont(QFont("Consolas", 8))
        fm = p.fontMetrics()
        tw = fm.horizontalAdvance(info) + 16
        box = QRectF(14, 34, tw, 22)
        p.setPen(QPen(QColor("#334155"), 1.0))
        p.setBrush(QColor(15, 23, 42, 215))
        p.drawRoundedRect(box, 5, 5)
        p.setPen(QColor("#E2E8F0"))
        p.drawText(box.adjusted(8, 0, -8, 0), Qt.AlignmentFlag.AlignVCenter, info)

    def _draw_empty_state(self, p: QPainter, w: int, h: int) -> None:
        p.setPen(QColor("#64748B"))
        p.setFont(QFont("Segoe UI", 11))
        p.drawText(
            QRectF(20, 0, w - 40, h),
            Qt.AlignmentFlag.AlignCenter,
            "No route points yet.\n\n"
            "1. Open Roblox and press Ctrl+Shift+F3 (or Shift+F3) to show Streaming stats\n"
            "2. Click 'Select OCR Region' and drag over Player Replication Focus\n"
            "3. Focus Roblox and move around — your route will draw live here!",
        )
