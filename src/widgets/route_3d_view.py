"""Pure NumPy + QPainter interactive 3D route viewer (orbit, pan, zoom, presets, elevation drop-lines)."""

from __future__ import annotations

import math
from typing import List, Optional, Tuple

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QMouseEvent, QPainter, QPainterPath, QPen, QPolygonF, QWheelEvent
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QWidget

from src.render_opt import ELEVATION_LUT, NUM_COLOR_BINS, SPEED_LUT, decimate_points, lod_limits
from src.route_store import RouteSession
from src.waypoint_store import Waypoint


class Route3DView(QWidget):
    """Hardware-agnostic 3D perspective viewer for Roblox (X, Y-up, Z) stud paths."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumSize(280, 220)

        self._active_route: Optional[RouteSession] = None
        self._compare_routes: List[RouteSession] = []
        self._waypoints: List[Waypoint] = []
        self._color_mode: str = "elevation"
        self._opt_mode: str = "balanced"
        self._scrub_index: Optional[int] = None

        # Orbit camera parameters (Roblox uses Y-up)
        self._yaw: float = math.radians(40.0)
        self._pitch: float = math.radians(32.0)
        self._distance: float = 120.0
        self._target: np.ndarray = np.array([0.0, 0.0, 0.0], dtype=np.float64)
        self._auto_fit: bool = True

        self._drag_mode: Optional[str] = None  # "orbit" or "pan"
        self._last_mouse: QPointF = QPointF()

        # Floating camera preset toolbar
        self._btn_bar = QWidget(self)
        lay = QHBoxLayout(self._btn_bar)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(5)
        for label, cb in [
            ("Iso", lambda: self.set_preset(40, 32)),
            ("Top", lambda: self.set_preset(0, 88)),
            ("Front", lambda: self.set_preset(0, 4)),
            ("Side", lambda: self.set_preset(90, 4)),
            ("Fit", self.fit_to_routes),
        ]:
            btn = QPushButton(label, self._btn_bar)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(
                "QPushButton { background: rgba(22, 27, 36, 210); color: #E2E8F0; "
                "border: 1px solid #334155; border-radius: 5px; padding: 3px 8px; font-size: 11px; }"
                "QPushButton:hover { background: rgba(38, 50, 68, 235); border-color: #38BDF8; }"
            )
            btn.clicked.connect(cb)
            lay.addWidget(btn)
        self._btn_bar.adjustSize()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._btn_bar.adjustSize()
        self._btn_bar.move(self.width() - self._btn_bar.width() - 12, 12)

    def set_preset(self, yaw_deg: float, pitch_deg: float) -> None:
        self._yaw = math.radians(yaw_deg)
        self._pitch = math.radians(pitch_deg)
        self.update()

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
            self._target = np.array([0.0, 0.0, 0.0], dtype=np.float64)
            self._distance = 120.0
            return
        rows = [[p.x, p.y, p.z] for r, _ in routes for p in r.points] + [[w.x, w.y, w.z] for w in vis_wps]
        coords = np.array(rows, dtype=np.float64)
        mins = coords.min(axis=0)
        maxs = coords.max(axis=0)
        self._target = (mins + maxs) * 0.5
        radius = float(np.linalg.norm(maxs - mins)) * 0.5
        self._distance = max(25.0, radius * 2.4)

    def _camera_basis(self) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        cy, sy = math.cos(self._yaw), math.sin(self._yaw)
        cp, sp = math.cos(self._pitch), math.sin(self._pitch)
        # Camera eye position orbiting target
        offset = np.array([cp * sy, sp, cp * cy], dtype=np.float64) * self._distance
        eye = self._target + offset
        forward = self._target - eye
        forward /= max(1e-9, float(np.linalg.norm(forward)))
        world_up = np.array([0.0, 1.0, 0.0], dtype=np.float64)
        right = np.cross(forward, world_up)
        rn = float(np.linalg.norm(right))
        if rn < 1e-6:
            right = np.array([1.0, 0.0, 0.0], dtype=np.float64)
        else:
            right /= rn
        up = np.cross(right, forward)
        return eye, right, up, forward

    def _project_points(self, pts_xyz: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Project (N, 3) world coordinates to (sx, sy, depth) arrays."""
        eye, right, up, forward = self._camera_basis()
        rel = pts_xyz - eye
        cx = rel @ right
        cy = rel @ up
        cz = rel @ forward

        focal = min(self.width(), self.height()) * 1.15
        safe_z = np.maximum(cz, 0.5)
        sx = self.width() * 0.5 + (cx / safe_z) * focal
        sy = self.height() * 0.5 - (cy / safe_z) * focal
        return sx, sy, cz

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._last_mouse = event.position()
        if event.button() == Qt.MouseButton.RightButton or (
            event.button() == Qt.MouseButton.LeftButton and event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            self._drag_mode = "pan"
            self._auto_fit = False
        elif event.button() == Qt.MouseButton.LeftButton:
            self._drag_mode = "orbit"
            self._auto_fit = False

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if not self._drag_mode:
            return
        delta = event.position() - self._last_mouse
        self._last_mouse = event.position()
        if self._drag_mode == "orbit":
            self._yaw -= delta.x() * 0.0085
            self._pitch = max(math.radians(-85.0), min(math.radians(88.5), self._pitch + delta.y() * 0.0085))
        elif self._drag_mode == "pan":
            _, right, up, _ = self._camera_basis()
            pan_scale = self._distance * 0.0018
            self._target = self._target - right * (delta.x() * pan_scale) + up * (delta.y() * pan_scale)
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._drag_mode = None

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y()
        if delta == 0:
            return
        self._auto_fit = False
        factor = 0.86 if delta > 0 else 1.16
        self._distance = max(5.0, min(50000.0, self._distance * factor))
        self.update()

    def paintEvent(self, event) -> None:
        if self._auto_fit:
            self._compute_auto_fit()

        max_pts, _, _, enable_aa_large = lod_limits(self._opt_mode)
        routes = self._visible_routes()
        vis_wps = [wp for wp in self._waypoints if wp.visible]
        total_pts = sum(len(r.points) for r, _ in routes)

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, enable_aa_large or total_pts < 1000)
        w, h = self.width(), self.height()
        p.fillRect(0, 0, w, h, QColor("#090D14"))

        if not routes and not vis_wps:
            p.setPen(QColor("#64748B"))
            p.setFont(QFont("Segoe UI", 11))
            p.drawText(
                QRectF(20, 0, w - 40, h),
                Qt.AlignmentFlag.AlignCenter,
                "3D Interactive Route View (Y = Elevation)\n\n"
                "Left-drag: Orbit  |  Right-drag / Shift+drag: Pan  |  Scroll: Zoom",
            )
            return

        xs = [pt.x for r, _ in routes for pt in r.points] + [wp.x for wp in vis_wps]
        ys = [pt.y for r, _ in routes for pt in r.points] + [wp.y for wp in vis_wps]
        zs = [pt.z for r, _ in routes for pt in r.points] + [wp.z for wp in vis_wps]
        y_min, y_max = min(ys), max(ys)
        s_max = 20.0
        for r, _ in routes:
            for pt in r.points:
                if pt.speed > s_max:
                    s_max = pt.speed
        s_min = 0.0

        # Draw 3D ground grid at y = y_min
        self._draw_floor_grid(p, min(xs), max(xs), min(zs), max(zs), y_min)

        multiple = len(routes) > 1
        marker_data: List[Tuple[np.ndarray, np.ndarray, bool, str]] = []
        p.setBrush(Qt.BrushStyle.NoBrush)

        for route, is_active in routes:
            max_idx = self._scrub_index if (is_active and self._scrub_index is not None) else None
            raw_pts = route.points if max_idx is None else route.points[: max(1, min(len(route.points), max_idx + 1))]
            if not raw_pts:
                continue

            pts = decimate_points(raw_pts, max_pts) if max_pts > 0 else raw_pts
            arr = np.array([[pt.x, pt.y, pt.z] for pt in pts], dtype=np.float64)
            sx, sy, cz = self._project_points(arr)
            use_mode = "solid" if (multiple and not is_active) else self._color_mode
            line_w = 2.6 if is_active else 2.0
            alpha = 245 if is_active else 195

            # Subtle vertical elevation drop-lines on active route (skipped in max_fps mode)
            if self._opt_mode != "max_fps" and is_active and (y_max - y_min) > 1.5 and len(pts) > 1:
                stride = max(1, len(pts) // 32)
                floor_arr = arr[::stride].copy()
                floor_arr[:, 1] = y_min
                fsx, fsy, fcz = self._project_points(floor_arr)
                drop_path = QPainterPath()
                for idx_f, orig_i in enumerate(range(0, len(pts), stride)):
                    if cz[orig_i] > 0.5 and fcz[idx_f] > 0.5:
                        drop_path.moveTo(sx[orig_i], sy[orig_i])
                        drop_path.lineTo(fsx[idx_f], fsy[idx_f])
                p.setPen(QPen(QColor(100, 116, 139, 55), 1.0))
                p.drawPath(drop_path)

            tp_path = QPainterPath()
            if use_mode == "solid":
                path = QPainterPath()
                started = False
                for i in range(len(pts)):
                    if cz[i] <= 0.5:
                        started = False
                        continue
                    if i > 0 and pts[i].is_teleport:
                        if cz[i - 1] > 0.5:
                            tp_path.moveTo(sx[i - 1], sy[i - 1])
                            tp_path.lineTo(sx[i], sy[i])
                        path.moveTo(sx[i], sy[i])
                        started = True
                    elif not started:
                        path.moveTo(sx[i], sy[i])
                        started = True
                    else:
                        path.lineTo(sx[i], sy[i])
                col = QColor(route.color)
                col.setAlpha(alpha)
                p.setPen(QPen(col, line_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawPath(path)
            else:
                # Color-binned QPainterPath batching (24 drawPath calls max instead of N drawLines)
                bins: List[Optional[QPainterPath]] = [None] * NUM_COLOR_BINS
                lut = ELEVATION_LUT if use_mode == "elevation" else SPEED_LUT
                vmin, vmax = (y_min, y_max) if use_mode == "elevation" else (s_min, s_max)
                inv_span = (NUM_COLOR_BINS - 1) / max(1e-4, vmax - vmin)
                max_bin = NUM_COLOR_BINS - 1

                for i in range(1, len(pts)):
                    if cz[i - 1] <= 0.5 or cz[i] <= 0.5:
                        continue
                    if pts[i].is_teleport:
                        tp_path.moveTo(sx[i - 1], sy[i - 1])
                        tp_path.lineTo(sx[i], sy[i])
                        continue
                    val = ((pts[i - 1].y + pts[i].y) * 0.5) if use_mode == "elevation" else pts[i].speed
                    b_idx = int((val - vmin) * inv_span)
                    if b_idx < 0:
                        b_idx = 0
                    elif b_idx > max_bin:
                        b_idx = max_bin
                    bp = bins[b_idx]
                    if bp is None:
                        bp = QPainterPath()
                        bins[b_idx] = bp
                    bp.moveTo(sx[i - 1], sy[i - 1])
                    bp.lineTo(sx[i], sy[i])

                for b_idx, bp in enumerate(bins):
                    if bp is not None:
                        p.setPen(QPen(lut[b_idx], line_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                        p.drawPath(bp)

            if not tp_path.isEmpty():
                p.setPen(QPen(QColor(244, 114, 182, 160), 1.3, Qt.PenStyle.DashLine))
                p.drawPath(tp_path)

            marker_data.append((arr[0], arr[-1], is_active, route.color))

        # Draw start & end markers
        for start_xyz, end_xyz, is_active, col_hex in marker_data:
            pair = np.vstack([start_xyz, end_xyz])
            msx, msy, mcz = self._project_points(pair)
            if mcz[0] > 0.5:
                p.setPen(QPen(QColor("#0F172A"), 1.5))
                p.setBrush(QColor("#22C55E"))
                p.drawEllipse(QPointF(msx[0], msy[0]), 5.0 if is_active else 3.8, 5.0 if is_active else 3.8)
            if mcz[1] > 0.5:
                pt_end = QPointF(msx[1], msy[1])
                if is_active:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QColor(0, 229, 255, 60))
                    p.drawEllipse(pt_end, 11.0, 11.0)
                    p.setPen(QPen(QColor("#FFFFFF"), 1.8))
                    p.setBrush(QColor("#00E5FF"))
                    p.drawEllipse(pt_end, 5.5, 5.5)
                else:
                    p.setPen(QPen(QColor("#0F172A"), 1.4))
                    p.setBrush(QColor(col_hex))
                    p.drawEllipse(pt_end, 4.2, 4.2)

        if vis_wps:
            self._draw_waypoints_3d(p, vis_wps, y_min)

        self._draw_axis_gizmo(p, w, h)

        # Header & controls hint
        p.setPen(QColor("#94A3B8"))
        p.setFont(QFont("Segoe UI", 9, QFont.Weight.DemiBold))
        p.drawText(14, 24, "3D PERSPECTIVE VIEW (Y = ELEVATION)")
        p.setPen(QColor("#64748B"))
        p.setFont(QFont("Consolas", 8))
        p.drawText(14, h - 12, "Drag: Orbit  |  Right-Drag: Pan  |  Scroll: Zoom")

    def _draw_waypoints_3d(self, p: QPainter, waypoints: List[Waypoint], y_floor: float) -> None:
        wp_arr = np.array([[w.x, w.y, w.z] for w in waypoints], dtype=np.float64)
        fl_arr = wp_arr.copy()
        fl_arr[:, 1] = y_floor
        wsx, wsy, wcz = self._project_points(wp_arr)
        fsx, fsy, fcz = self._project_points(fl_arr)

        p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        fm = p.fontMetrics()
        for i, wp in enumerate(waypoints):
            if wcz[i] <= 0.5:
                continue
            col = QColor(wp.color)
            sp = QPointF(wsx[i], wsy[i])
            if fcz[i] > 0.5:
                drop_col = QColor(col)
                drop_col.setAlpha(135)
                p.setPen(QPen(drop_col, 1.2, Qt.PenStyle.DashLine))
                p.drawLine(sp, QPointF(fsx[i], fsy[i]))

            r = 6.0
            diamond = QPolygonF([
                QPointF(sp.x(), sp.y() - r),
                QPointF(sp.x() + r, sp.y()),
                QPointF(sp.x(), sp.y() + r),
                QPointF(sp.x() - r, sp.y()),
            ])
            p.setPen(QPen(QColor("#0F172A"), 2.0))
            p.setBrush(col)
            p.drawPolygon(diamond)

            tw = fm.horizontalAdvance(wp.name) + 10
            box = QRectF(sp.x() + 9, sp.y() - 9, tw, 17)
            p.setPen(QPen(col, 1.0))
            p.setBrush(QColor(11, 15, 23, 215))
            p.drawRoundedRect(box, 4, 4)
            p.setPen(QColor("#F8FAFC"))
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, wp.name)

    def _draw_floor_grid(self, p: QPainter, x0: float, x1: float, z0: float, z1: float, y_floor: float) -> None:
        span = max(20.0, x1 - x0, z1 - z0) * 1.25
        cx = (x0 + x1) * 0.5
        cz = (z0 + z1) * 0.5
        half = span * 0.5
        steps = 8
        grid_vals = np.linspace(-half, half, steps + 1)

        p.setPen(QPen(QColor(30, 41, 59, 145), 1.0))
        for v in grid_vals:
            line_x = np.array([[cx - half, y_floor, cz + v], [cx + half, y_floor, cz + v]], dtype=np.float64)
            sx, sy, cz_d = self._project_points(line_x)
            if cz_d[0] > 0.5 and cz_d[1] > 0.5:
                p.drawLine(QPointF(sx[0], sy[0]), QPointF(sx[1], sy[1]))

            line_z = np.array([[cx + v, y_floor, cz - half], [cx + v, y_floor, cz + half]], dtype=np.float64)
            sx2, sy2, cz_d2 = self._project_points(line_z)
            if cz_d2[0] > 0.5 and cz_d2[1] > 0.5:
                p.drawLine(QPointF(sx2[0], sy2[0]), QPointF(sx2[1], sy2[1]))

    def _draw_axis_gizmo(self, p: QPainter, w: int, h: int) -> None:
        _, right, up, _ = self._camera_basis()
        origin = QPointF(w - 52, h - 52)
        length = 28.0
        axes = [
            (np.array([1.0, 0.0, 0.0]), QColor("#EF4444"), "X"),
            (np.array([0.0, 1.0, 0.0]), QColor("#22C55E"), "Y"),
            (np.array([0.0, 0.0, 1.0]), QColor("#3B82F6"), "Z"),
        ]
        p.setFont(QFont("Consolas", 8, QFont.Weight.Bold))
        for vec, col, lbl in axes:
            dx = float(np.dot(vec, right)) * length
            dy = -float(np.dot(vec, up)) * length
            end = QPointF(origin.x() + dx, origin.y() + dy)
            p.setPen(QPen(col, 2.0))
            p.drawLine(origin, end)
            p.drawText(int(end.x() + (4 if dx >= 0 else -10)), int(end.y() + 4), lbl)
