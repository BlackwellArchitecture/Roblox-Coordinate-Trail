"""Main application window for Roblox Coords Reader (2D/3D Viewer, Minimap, Route Comparison)."""

from __future__ import annotations

import os
import re
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont, QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from src.app_logger import LOGS_DIR, AppLogger
from src.capture_worker import CaptureWorker
from src.config import ROUTES_DIR, AppConfig, RegionRect, load_config, save_config
from src.window_monitor import get_primary_screen_size
from src.hotkeys import GlobalHotkeyManager
from src.route_store import COMPARISON_PALETTE, RouteSession
from src.waypoint_store import (
    WAYPOINT_COLORS,
    Waypoint,
    load_persistent_waypoints,
    save_persistent_waypoints,
)
from src.widgets.minimap_overlay import MinimapOverlay
from src.widgets.region_selector import RegionSelectorOverlay
from src.widgets.route_2d_view import Route2DView
from src.widgets.route_3d_view import Route3DView

DARK_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #0F141E;
    color: #E2E8F0;
    font-family: "Segoe UI", sans-serif;
    font-size: 12px;
}
QGroupBox {
    background-color: #151C28;
    border: 1px solid #243044;
    border-radius: 8px;
    margin-top: 10px;
    padding: 10px 10px 8px 10px;
    font-weight: 600;
    color: #94A3B8;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 4px;
    color: #38BDF8;
}
QPushButton {
    background-color: #1E293B;
    color: #F1F5F9;
    border: 1px solid #334155;
    border-radius: 6px;
    padding: 6px 12px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #29384F;
    border-color: #38BDF8;
}
QPushButton:checked {
    background-color: #0284C7;
    border-color: #38BDF8;
    color: #FFFFFF;
}
QPushButton:disabled {
    background-color: #161E2B;
    color: #475569;
    border-color: #1E293B;
}
QTabWidget::pane {
    border: 1px solid #243044;
    border-radius: 8px;
    background-color: #111824;
    top: -1px;
}
QTabBar::tab {
    background-color: #161E2C;
    color: #94A3B8;
    border: 1px solid #243044;
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    padding: 6px 11px;
    margin-right: 2px;
    font-weight: 600;
}
QTabBar::tab:selected {
    background-color: #1E293B;
    color: #38BDF8;
    border-color: #38BDF8;
}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background-color: #0B0F17;
    color: #F1F5F9;
    border: 1px solid #334155;
    border-radius: 5px;
    padding: 4px 8px;
}
QListWidget {
    background-color: #0B0F17;
    border: 1px solid #243044;
    border-radius: 6px;
    padding: 4px;
}
QListWidget::item {
    padding: 5px 6px;
    border-radius: 4px;
}
QListWidget::item:selected {
    background-color: #1E3A5F;
}
QSlider::groove:horizontal {
    height: 5px;
    background: #1E293B;
    border-radius: 3px;
}
QSlider::handle:horizontal {
    background: #38BDF8;
    width: 14px;
    height: 14px;
    margin: -5px 0;
    border-radius: 7px;
}
QSplitter::handle {
    background-color: #1E293B;
}
"""


def _make_swatch_icon(color_hex: str) -> QIcon:
    pix = QPixmap(12, 12)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color_hex))
    p.drawRoundedRect(1, 1, 10, 10, 3, 3)
    p.end()
    return QIcon(pix)


def _format_duration(seconds: float) -> str:
    s = max(0, int(round(seconds)))
    m, sec = divmod(s, 60)
    h, m = divmod(m, 60)
    if h > 0:
        return f"{h:d}:{m:02d}:{sec:02d}"
    return f"{m:02d}:{sec:02d}"


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*]+', "_", name).strip()
    return cleaned or f"route_{datetime.now().strftime('%Y%m%d_%H%M%S')}"


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Roblox Coords Reader — Studs OCR & 2D/3D Route Mapper")
        self.resize(1340, 820)
        self.setMinimumSize(1020, 660)
        self.setStyleSheet(DARK_STYLESHEET)

        self._config: AppConfig = load_config()
        self._active_route = RouteSession()
        self._compare_routes: List[RouteSession] = []
        self._waypoints: List[Waypoint] = load_persistent_waypoints()
        self._last_live_xyz: Optional[tuple[float, float, float]] = None
        self._wp_custom_color: str = WAYPOINT_COLORS[0][1]
        self._color_palette_idx = 1

        self._scanning = True
        self._selector_overlay: Optional[RegionSelectorOverlay] = None

        # Coalesced UI repaint timer (prevents lag spikes at 2,000-10,000+ points)
        self._views_dirty = False
        self._stats_dirty = False
        self._stats_tick_counter = 0
        self._ui_flush_timer = QTimer(self)
        self._ui_flush_timer.setInterval(50)
        self._ui_flush_timer.timeout.connect(self._flush_dirty_ui)
        self._ui_flush_timer.start()

        # Post-scan playback scrubber state
        self._playing = False
        self._playback_speed = 1.0
        self._scrub_timer = QTimer(self)
        self._scrub_timer.setInterval(50)
        self._scrub_timer.timeout.connect(self._on_scrub_tick)

        # Minimap overlay
        self._minimap = MinimapOverlay(self._config.minimap)
        self._minimap.geometry_changed.connect(self._on_minimap_geometry_changed)

        # Build UI
        self._build_ui()
        self._sync_ui_from_config()

        # Dual session + diagnostic logger
        self._logger = AppLogger()
        self._logger.log_session_header(asdict(self._config), get_primary_screen_size())

        # Background OCR capture thread
        self._worker = CaptureWorker(self._config, self, logger=self._logger)
        self._worker.coord_received.connect(self._on_coord_received)
        self._worker.telemetry_updated.connect(self._on_telemetry_updated)
        self._worker.preview_updated.connect(self._on_preview_updated)
        self._worker.start()

        # Register global hotkeys (anti-cheat safe Win32 RegisterHotKey)
        self._hotkeys = GlobalHotkeyManager(self)
        self._hotkeys.toggle_minimap.connect(self._toggle_minimap_hotkey)
        self._hotkeys.toggle_lock_minimap.connect(self._toggle_lock_hotkey)
        self._hotkeys.toggle_scanning.connect(self._toggle_scan_clicked)
        self._hotkeys.drop_waypoint.connect(self._drop_waypoint_at_current)
        QApplication.instance().installNativeEventFilter(self._hotkeys)

        # Load previously saved routes list & waypoints
        self._refresh_saved_routes_list()
        self._rebuild_waypoints_list()
        self._refresh_views()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._hotkeys.register_for_hwnd(int(self.winId()))
        self._minimap.apply_config(self._config.minimap)

    def closeEvent(self, event) -> None:
        if self._config.auto_save_routes and len(self._active_route.points) >= 5 and not self._active_route.file_path:
            try:
                out = ROUTES_DIR / f"{_safe_filename(self._active_route.name)}.json"
                self._active_route.save_json(out)
            except Exception:
                pass
        save_config(self._config)
        save_persistent_waypoints(self._waypoints)
        self._hotkeys.unregister_all()
        self._worker.stop()
        self._logger.info("session_close", "Application closing")
        self._logger.close()
        self._minimap.close()
        super().closeEvent(event)

    # ------------------------------------------------------------------ UI setup

    def _build_ui(self) -> None:
        root = QWidget(self)
        self.setCentralWidget(root)
        main_v = QVBoxLayout(root)
        main_v.setContentsMargins(10, 8, 10, 8)
        main_v.setSpacing(8)

        # ---- TOP ACTION BAR ----
        top_bar = QFrame(self)
        top_bar.setStyleSheet(
            "QFrame { background-color: #151C28; border: 1px solid #243044; border-radius: 8px; }"
        )
        tb = QHBoxLayout(top_bar)
        tb.setContentsMargins(10, 7, 10, 7)
        tb.setSpacing(8)

        self._scan_btn = QPushButton("● Scanning")
        self._scan_btn.setCheckable(True)
        self._scan_btn.setChecked(True)
        self._scan_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._scan_btn.setStyleSheet(
            "QPushButton { background: #1E293B; color: #F8FAFC; border: 1px solid #334155; padding: 6px 14px; border-radius: 6px; font-weight: 700; }"
            "QPushButton:checked { background: #059669; border-color: #34D399; color: #FFFFFF; }"
        )
        self._scan_btn.clicked.connect(self._toggle_scan_clicked)
        tb.addWidget(self._scan_btn)

        self._region_btn = QPushButton("Select OCR Region")
        self._region_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._region_btn.clicked.connect(self._open_region_selector)
        tb.addWidget(self._region_btn)

        # Prominent "Minimap" toggle button
        self._minimap_btn = QPushButton("Minimap")
        self._minimap_btn.setCheckable(True)
        self._minimap_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._minimap_btn.setToolTip("Toggle realtime transparent Minimap overlay (Ctrl+Shift+M)")
        self._minimap_btn.clicked.connect(self._on_minimap_toggled)
        tb.addWidget(self._minimap_btn)

        self._lock_minimap_btn = QPushButton("Locked")
        self._lock_minimap_btn.setCheckable(True)
        self._lock_minimap_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._lock_minimap_btn.setToolTip("Lock = click-through; Unlock = drag & resize Minimap (Ctrl+Shift+L)")
        self._lock_minimap_btn.clicked.connect(self._on_lock_toggled)
        tb.addWidget(self._lock_minimap_btn)

        sep1 = QFrame()
        sep1.setFrameShape(QFrame.Shape.VLine)
        sep1.setStyleSheet("color: #2D3B52;")
        tb.addWidget(sep1)

        # View Mode switcher: 2D / 3D / Split
        self._view_group = QButtonGroup(self)
        self._btn_2d = QPushButton("2D Map")
        self._btn_3d = QPushButton("3D View")
        self._btn_split = QPushButton("Split 2D+3D")
        for btn, mode in [(self._btn_2d, "2d"), (self._btn_3d, "3d"), (self._btn_split, "split")]:
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self._view_group.addButton(btn)
            btn.clicked.connect(lambda _=False, m=mode: self._set_view_mode(m))
            tb.addWidget(btn)

        # Color mode selector
        tb.addWidget(QLabel("Color:"))
        self._color_combo = QComboBox()
        self._color_combo.addItems(["Elevation (Y)", "Speed (studs/s)", "Route Color"])
        self._color_combo.currentIndexChanged.connect(self._on_color_mode_changed)
        tb.addWidget(self._color_combo)

        tb.addStretch(1)

        # Status & Resource Telemetry pills
        self._status_pill = QLabel("Waiting for Roblox")
        self._status_pill.setStyleSheet(
            "QLabel { background: #2D2212; color: #FBBF24; border: 1px solid #92400E; "
            "border-radius: 10px; padding: 4px 10px; font-weight: 700; }"
        )
        tb.addWidget(self._status_pill)

        self._perf_pill = QLabel("OCR: 0.0 Hz | 0.0 ms | CPU: 0.0% | RAM: 0 MB")
        self._perf_pill.setFont(QFont("Consolas", 9))
        self._perf_pill.setStyleSheet(
            "QLabel { background: #0B0F17; color: #94A3B8; border: 1px solid #243044; "
            "border-radius: 8px; padding: 4px 10px; }"
        )
        tb.addWidget(self._perf_pill)

        main_v.addWidget(top_bar)

        # ---- BODY SPLITTER (Left Sidebar + Right 2D/3D Viewport) ----
        body_split = QSplitter(Qt.Orientation.Horizontal, self)
        body_split.setChildrenCollapsible(False)

        # Left Tabbed Sidebar
        self._sidebar_tabs = QTabWidget()
        self._sidebar_tabs.setMinimumWidth(335)
        self._sidebar_tabs.setMaximumWidth(420)

        self._sidebar_tabs.addTab(self._build_live_tab(), "Live")
        self._sidebar_tabs.addTab(self._build_routes_tab(), "Routes")
        self._sidebar_tabs.addTab(self._build_waypoints_tab(), "Waypoints")
        self._sidebar_tabs.addTab(self._build_minimap_tab(), "Minimap")
        self._sidebar_tabs.addTab(self._build_settings_tab(), "Settings")
        body_split.addWidget(self._sidebar_tabs)

        # Right Viewport Container (2D / 3D / Split + Post-Scan Scrubber Bar)
        right_panel = QWidget()
        rv = QVBoxLayout(right_panel)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(6)

        self._view_stack = QStackedWidget()
        self._view_2d = Route2DView()
        self._view_3d = Route3DView()

        # Split container holds both 2D and 3D side-by-side when Split mode is chosen
        self._split_container = QSplitter(Qt.Orientation.Horizontal)
        self._split_placeholder_2d = QWidget()
        self._split_placeholder_3d = QWidget()

        self._page_2d = QWidget()
        self._page_2d_lay = QVBoxLayout(self._page_2d)
        self._page_2d_lay.setContentsMargins(0, 0, 0, 0)

        self._page_3d = QWidget()
        self._page_3d_lay = QVBoxLayout(self._page_3d)
        self._page_3d_lay.setContentsMargins(0, 0, 0, 0)

        self._view_stack.addWidget(self._page_2d)
        self._view_stack.addWidget(self._page_3d)
        self._view_stack.addWidget(self._split_container)
        rv.addWidget(self._view_stack, 1)

        # Bottom Post-Scan Playback Scrubber Bar
        scrub_bar = QFrame()
        scrub_bar.setStyleSheet(
            "QFrame { background-color: #151C28; border: 1px solid #243044; border-radius: 8px; }"
        )
        sb = QHBoxLayout(scrub_bar)
        sb.setContentsMargins(10, 6, 10, 6)
        sb.setSpacing(8)

        self._play_btn = QPushButton("▶ Replay")
        self._play_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._play_btn.clicked.connect(self._toggle_playback)
        sb.addWidget(self._play_btn)

        self._speed_combo = QComboBox()
        self._speed_combo.addItems(["1x", "2x", "5x", "10x"])
        self._speed_combo.currentTextChanged.connect(self._on_playback_speed_changed)
        sb.addWidget(self._speed_combo)

        self._scrub_slider = QSlider(Qt.Orientation.Horizontal)
        self._scrub_slider.setMinimum(0)
        self._scrub_slider.setMaximum(0)
        self._scrub_slider.valueChanged.connect(self._on_scrub_slider_changed)
        sb.addWidget(self._scrub_slider, 1)

        self._scrub_lbl = QLabel("Full Route")
        self._scrub_lbl.setFont(QFont("Consolas", 9))
        self._scrub_lbl.setMinimumWidth(145)
        self._scrub_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        sb.addWidget(self._scrub_lbl)

        self._full_btn = QPushButton("Full")
        self._full_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._full_btn.clicked.connect(self._reset_scrub_to_full)
        sb.addWidget(self._full_btn)

        rv.addWidget(scrub_bar)
        body_split.addWidget(right_panel)
        body_split.setSizes([355, 960])

        main_v.addWidget(body_split, 1)

    def _build_live_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)

        # Live Coordinates Card
        coord_box = QGroupBox("Live Coordinates (Studs)")
        cg = QGridLayout(coord_box)
        cg.setSpacing(6)
        self._lbl_x = self._make_coord_badge("X", "--", "#F87171")
        self._lbl_y = self._make_coord_badge("Y", "--", "#4ADE80")
        self._lbl_z = self._make_coord_badge("Z", "--", "#60A5FA")
        cg.addWidget(self._lbl_x[0], 0, 0)
        cg.addWidget(self._lbl_y[0], 0, 1)
        cg.addWidget(self._lbl_z[0], 0, 2)
        lay.addWidget(coord_box)

        # Live OCR Region Preview Card
        prev_box = QGroupBox("Live OCR Region Preview")
        pv = QVBoxLayout(prev_box)
        pv.setSpacing(6)
        self._preview_img_lbl = QLabel("Waiting for Roblox focus & OCR frame...")
        self._preview_img_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._preview_img_lbl.setMinimumHeight(54)
        self._preview_img_lbl.setMaximumHeight(96)
        self._preview_img_lbl.setStyleSheet(
            "QLabel { background: #070A10; border: 1px solid #1E293B; border-radius: 5px; color: #64748B; }"
        )
        pv.addWidget(self._preview_img_lbl)

        self._preview_ocr_lbl = QLabel("OCR: —")
        self._preview_ocr_lbl.setFont(QFont("Consolas", 8))
        self._preview_ocr_lbl.setWordWrap(True)
        self._preview_ocr_lbl.setStyleSheet("color: #94A3B8;")
        pv.addWidget(self._preview_ocr_lbl)

        self._region_info_lbl = QLabel("")
        self._region_info_lbl.setFont(QFont("Consolas", 8))
        self._region_info_lbl.setStyleSheet("color: #64748B;")
        pv.addWidget(self._region_info_lbl)
        lay.addWidget(prev_box)

        # Route Telemetry / Stats Card
        stats_box = QGroupBox("Route Statistics")
        sg = QGridLayout(stats_box)
        sg.setHorizontalSpacing(10)
        sg.setVerticalSpacing(5)
        self._stat_labels = {}
        stat_defs = [
            ("points", "Points", "0"),
            ("duration", "Duration", "00:00"),
            ("dist2d", "2D Distance", "0.0 studs"),
            ("dist3d", "3D Distance", "0.0 studs"),
            ("cur_spd", "Current Speed", "0.0 studs/s"),
            ("avg_spd", "Avg Speed", "0.0 studs/s"),
            ("max_spd", "Max Speed", "0.0 studs/s"),
            ("elev_range", "Elevation (Y)", "—"),
            ("elev_gain", "Climb Gain", "0.0 studs"),
        ]
        for idx, (key, title, init_val) in enumerate(stat_defs):
            r = idx
            k_lbl = QLabel(title)
            k_lbl.setStyleSheet("color: #94A3B8;")
            v_lbl = QLabel(init_val)
            v_lbl.setFont(QFont("Consolas", 9, QFont.Weight.Bold))
            v_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            v_lbl.setStyleSheet("color: #F1F5F9;")
            sg.addWidget(k_lbl, r, 0)
            sg.addWidget(v_lbl, r, 1)
            self._stat_labels[key] = v_lbl
        lay.addWidget(stats_box)

        # Quick Actions
        act_box = QGroupBox("Quick Route Actions")
        ag = QGridLayout(act_box)
        btn_new = QPushButton("New / Clear Route")
        btn_new.clicked.connect(self._new_clear_route)
        btn_save = QPushButton("Save JSON")
        btn_save.clicked.connect(self._save_active_json)
        btn_csv = QPushButton("Export CSV")
        btn_csv.clicked.connect(self._export_active_csv)
        btn_cmp = QPushButton("Load Compare Route")
        btn_cmp.clicked.connect(self._load_compare_dialog)
        ag.addWidget(btn_new, 0, 0)
        ag.addWidget(btn_save, 0, 1)
        ag.addWidget(btn_csv, 1, 0)
        ag.addWidget(btn_cmp, 1, 1)
        lay.addWidget(act_box)

        lay.addStretch(1)
        scroll.setWidget(inner)
        return scroll

    @staticmethod
    def _make_coord_badge(axis: str, value: str, color: str) -> tuple[QFrame, QLabel]:
        card = QFrame()
        card.setStyleSheet("QFrame { background: #0B0F17; border: 1px solid #243044; border-radius: 6px; }")
        v = QVBoxLayout(card)
        v.setContentsMargins(6, 6, 6, 6)
        v.setSpacing(2)
        ax_lbl = QLabel(axis)
        ax_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ax_lbl.setStyleSheet(f"color: {color}; font-weight: 800; font-size: 11px; border: none;")
        val_lbl = QLabel(value)
        val_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        val_lbl.setFont(QFont("Consolas", 11, QFont.Weight.Bold))
        val_lbl.setStyleSheet("color: #F8FAFC; border: none;")
        v.addWidget(ax_lbl)
        v.addWidget(val_lbl)
        return card, val_lbl

    def _build_routes_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)

        # Active route metadata
        cur_box = QGroupBox("Active Recording")
        cv = QVBoxLayout(cur_box)
        self._route_name_edit = QLineEdit(self._active_route.name)
        self._route_name_edit.textEdited.connect(self._on_route_name_edited)
        cv.addWidget(self._route_name_edit)

        row1 = QHBoxLayout()
        b_save = QPushButton("Save JSON")
        b_save.clicked.connect(self._save_active_json)
        b_csv = QPushButton("Export CSV")
        b_csv.clicked.connect(self._export_active_csv)
        b_clean = QPushButton("Clean Spikes")
        b_clean.setToolTip("Repair slashed-zero (9->0) OCR misreads and strip impossible spikes from the active route")
        b_clean.clicked.connect(self._clean_active_route_spikes)
        b_clear = QPushButton("Clear")
        b_clear.clicked.connect(self._new_clear_route)
        row1.addWidget(b_save)
        row1.addWidget(b_csv)
        row1.addWidget(b_clean)
        row1.addWidget(b_clear)
        cv.addLayout(row1)
        lay.addWidget(cur_box)

        # Comparison Overlay List
        cmp_box = QGroupBox("Overlaid Routes (Compare Runs)")
        cmp_v = QVBoxLayout(cmp_box)
        hint = QLabel("Check routes below to overlay them together in 2D, 3D, and Minimap.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #94A3B8; font-size: 11px;")
        cmp_v.addWidget(hint)

        self._compare_list = QListWidget()
        self._compare_list.itemChanged.connect(self._on_compare_item_changed)
        cmp_v.addWidget(self._compare_list, 1)

        c_row = QHBoxLayout()
        b_add = QPushButton("Load File(s)")
        b_add.clicked.connect(self._load_compare_dialog)
        b_view_active = QPushButton("Open as Active")
        b_view_active.setToolTip("Load selected comparison route as the active route for stats & replay")
        b_view_active.clicked.connect(self._promote_compare_to_active)
        b_rem = QPushButton("Remove")
        b_rem.clicked.connect(self._remove_selected_compare)
        c_row.addWidget(b_add)
        c_row.addWidget(b_view_active)
        c_row.addWidget(b_rem)
        cmp_v.addLayout(c_row)
        lay.addWidget(cmp_box, 1)

        # Saved routes folder quick browser
        saved_box = QGroupBox("Saved Routes Library (./routes)")
        sv = QVBoxLayout(saved_box)
        self._saved_list = QListWidget()
        self._saved_list.setMaximumHeight(150)
        self._saved_list.itemDoubleClicked.connect(self._on_saved_route_double_clicked)
        sv.addWidget(self._saved_list)

        s_row = QHBoxLayout()
        b_overlay = QPushButton("Add to Overlay")
        b_overlay.clicked.connect(self._add_selected_saved_to_overlay)
        b_open_dir = QPushButton("Open Folder")
        b_open_dir.clicked.connect(self._open_routes_folder)
        b_ref = QPushButton("Refresh")
        b_ref.clicked.connect(self._refresh_saved_routes_list)
        s_row.addWidget(b_overlay)
        s_row.addWidget(b_open_dir)
        s_row.addWidget(b_ref)
        sv.addLayout(s_row)
        lay.addWidget(saved_box)
        return w

    def _build_waypoints_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)

        # Create Waypoint Card
        add_box = QGroupBox("Place Waypoint")
        av = QVBoxLayout(add_box)
        av.setSpacing(6)

        form = QFormLayout()
        form.setSpacing(6)
        self._wp_name_edit = QLineEdit()
        self._wp_name_edit.setPlaceholderText("Name (e.g. Base, Spawn, Loot)")
        form.addRow("Name:", self._wp_name_edit)

        col_row = QHBoxLayout()
        self._wp_color_combo = QComboBox()
        for cname, chex in WAYPOINT_COLORS:
            self._wp_color_combo.addItem(_make_swatch_icon(chex), cname, chex)
        self._wp_color_combo.currentIndexChanged.connect(self._on_wp_color_combo_changed)
        col_row.addWidget(self._wp_color_combo, 1)

        self._wp_pick_color_btn = QPushButton("Custom...")
        self._wp_pick_color_btn.clicked.connect(self._pick_wp_custom_color)
        col_row.addWidget(self._wp_pick_color_btn)
        form.addRow("Color:", col_row)

        self._wp_stay_chk = QCheckBox("Stay after Clear Route (Persistent)")
        self._wp_stay_chk.setToolTip(
            "Unchecked = Temporary (clears when you click New / Clear Route).\n"
            "Checked = Stays saved even after clearing routes or restarting the app."
        )
        form.addRow(self._wp_stay_chk)
        av.addLayout(form)

        btn_here = QPushButton("Drop at Standing Position (Ctrl+Shift+W)")
        btn_here.setStyleSheet(
            "QPushButton { background: #0284C7; color: #FFFFFF; border: none; padding: 7px 10px; font-weight: 700; }"
            "QPushButton:hover { background: #0EA5E9; }"
        )
        btn_here.clicked.connect(self._drop_waypoint_at_current)
        av.addWidget(btn_here)

        # Custom coordinate inputs
        coord_row = QHBoxLayout()
        coord_row.setSpacing(4)
        self._wp_x_spin = QDoubleSpinBox()
        self._wp_y_spin = QDoubleSpinBox()
        self._wp_z_spin = QDoubleSpinBox()
        for sp, prefix in [(self._wp_x_spin, "X: "), (self._wp_y_spin, "Y: "), (self._wp_z_spin, "Z: ")]:
            sp.setRange(-1_000_000.0, 1_000_000.0)
            sp.setDecimals(2)
            sp.setPrefix(prefix)
            coord_row.addWidget(sp)
        av.addLayout(coord_row)

        btn_custom = QPushButton("Add at Custom Coordinate")
        btn_custom.clicked.connect(self._add_waypoint_custom)
        av.addWidget(btn_custom)
        lay.addWidget(add_box)

        # Waypoints List Card
        list_box = QGroupBox("Waypoints (2D, 3D & Minimap)")
        lv = QVBoxLayout(list_box)
        lv.setSpacing(6)

        self._wp_list = QListWidget()
        self._wp_list.itemChanged.connect(self._on_wp_item_changed)
        lv.addWidget(self._wp_list, 1)

        r1 = QHBoxLayout()
        b_toggle_stay = QPushButton("Stay / Temp")
        b_toggle_stay.setToolTip("Toggle selected waypoint between Stay (Persistent) and Temporary")
        b_toggle_stay.clicked.connect(self._toggle_selected_wp_persistence)
        b_edit = QPushButton("Edit")
        b_edit.setToolTip("Rename or change color of the selected waypoint")
        b_edit.clicked.connect(self._edit_selected_wp)
        b_del = QPushButton("Delete")
        b_del.clicked.connect(self._delete_selected_wp)
        r1.addWidget(b_toggle_stay)
        r1.addWidget(b_edit)
        r1.addWidget(b_del)
        lv.addLayout(r1)

        r2 = QHBoxLayout()
        b_clr_temp = QPushButton("Clear Temporary")
        b_clr_temp.clicked.connect(self._clear_temporary_waypoints)
        b_clr_all = QPushButton("Clear All (incl. Stay)")
        b_clr_all.clicked.connect(self._clear_all_waypoints)
        r2.addWidget(b_clr_temp)
        r2.addWidget(b_clr_all)
        lv.addLayout(r2)

        lay.addWidget(list_box, 1)
        return w

    def _build_minimap_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)

        box = QGroupBox("Realtime Minimap Overlay")
        f = QFormLayout(box)
        f.setSpacing(8)

        self._mm_enable_chk = QCheckBox("Enable Minimap Overlay (Ctrl+Shift+M)")
        self._mm_enable_chk.toggled.connect(self._on_minimap_settings_changed)
        f.addRow(self._mm_enable_chk)

        self._mm_lock_chk = QCheckBox("Click-Through Locked (Ctrl+Shift+L)")
        self._mm_lock_chk.setToolTip("Uncheck to drag & resize the Minimap on your screen.")
        self._mm_lock_chk.toggled.connect(self._on_minimap_settings_changed)
        f.addRow(self._mm_lock_chk)

        self._mm_roblox_only_chk = QCheckBox("Only show when Roblox is active")
        self._mm_roblox_only_chk.toggled.connect(self._on_minimap_settings_changed)
        f.addRow(self._mm_roblox_only_chk)

        self._mm_autofit_chk = QCheckBox("Auto-fit entire route")
        self._mm_autofit_chk.toggled.connect(self._on_minimap_settings_changed)
        f.addRow(self._mm_autofit_chk)

        self._mm_follow_chk = QCheckBox("Follow player center (when Auto-fit off)")
        self._mm_follow_chk.toggled.connect(self._on_minimap_settings_changed)
        f.addRow(self._mm_follow_chk)

        self._mm_zoom_slider = QSlider(Qt.Orientation.Horizontal)
        self._mm_zoom_slider.setRange(10, 600)
        self._mm_zoom_slider.valueChanged.connect(self._on_minimap_settings_changed)
        f.addRow("Manual Zoom:", self._mm_zoom_slider)

        self._mm_opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self._mm_opacity_slider.setRange(25, 100)
        self._mm_opacity_slider.valueChanged.connect(self._on_minimap_settings_changed)
        f.addRow("Opacity:", self._mm_opacity_slider)

        self._mm_color_combo = QComboBox()
        self._mm_color_combo.addItems(["Elevation (Y)", "Speed (studs/s)", "Solid Cyan"])
        self._mm_color_combo.currentIndexChanged.connect(self._on_minimap_settings_changed)
        f.addRow("Line Color:", self._mm_color_combo)

        self._mm_grid_chk = QCheckBox("Show stud grid")
        self._mm_grid_chk.toggled.connect(self._on_minimap_settings_changed)
        f.addRow(self._mm_grid_chk)

        self._mm_coords_chk = QCheckBox("Show live (X, Y, Z) footer")
        self._mm_coords_chk.toggled.connect(self._on_minimap_settings_changed)
        f.addRow(self._mm_coords_chk)

        self._mm_trail_chk = QCheckBox("Trail-only mode (recent seconds)")
        self._mm_trail_chk.toggled.connect(self._on_minimap_settings_changed)
        f.addRow(self._mm_trail_chk)

        self._mm_trail_spin = QSpinBox()
        self._mm_trail_spin.setRange(5, 600)
        self._mm_trail_spin.setSuffix(" s")
        self._mm_trail_spin.valueChanged.connect(self._on_minimap_settings_changed)
        f.addRow("Trail Window:", self._mm_trail_spin)

        btn_reset = QPushButton("Reset Minimap Position & Size")
        btn_reset.clicked.connect(self._reset_minimap_geometry)
        f.addRow(btn_reset)

        lay.addWidget(box)

        tip = QLabel(
            "Tip: Press Ctrl+Shift+L anytime while in-game to unlock the Minimap, "
            "drag it to any corner (or resize from its bottom-right grip), then press "
            "Ctrl+Shift+L again to lock click-through!"
        )
        tip.setWordWrap(True)
        tip.setStyleSheet("color: #94A3B8; padding: 6px;")
        lay.addWidget(tip)
        lay.addStretch(1)
        scroll.setWidget(inner)
        return scroll

    def _build_settings_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)

        # Performance profile
        perf_box = QGroupBox("CPU / RAM Performance Profile")
        pv = QVBoxLayout(perf_box)
        prow = QHBoxLayout()
        self._prof_ultra = QPushButton("Ultra-Light\n5 Hz")
        self._prof_bal = QPushButton("Balanced\n12 Hz")
        self._prof_high = QPushButton("High-Speed\n25 Hz")
        for b, key in [
            (self._prof_ultra, "ultra_light"),
            (self._prof_bal, "balanced"),
            (self._prof_high, "high_speed"),
        ]:
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, k=key: self._apply_perf_profile(k))
            prow.addWidget(b)
        pv.addLayout(prow)

        pf = QFormLayout()
        self._poll_hz_slider = QSlider(Qt.Orientation.Horizontal)
        self._poll_hz_slider.setRange(2, 30)
        self._poll_hz_slider.valueChanged.connect(self._on_settings_changed)
        self._poll_hz_lbl = QLabel("12 Hz")
        hz_row = QHBoxLayout()
        hz_row.addWidget(self._poll_hz_slider, 1)
        hz_row.addWidget(self._poll_hz_lbl)
        pf.addRow("OCR Poll Rate:", hz_row)

        self._opt_combo = QComboBox()
        self._opt_combo.addItems([
            "Balanced — Smart LOD (Recommended)",
            "Max FPS — Aggressive LOD (20k+ pts)",
            "Off — Full Quality (Every Point)",
        ])
        self._opt_combo.currentIndexChanged.connect(self._on_settings_changed)
        pf.addRow("Render Optimize:", self._opt_combo)

        self._opt_desc_lbl = QLabel("")
        self._opt_desc_lbl.setWordWrap(True)
        self._opt_desc_lbl.setStyleSheet("color: #94A3B8; font-size: 11px;")
        pf.addRow(self._opt_desc_lbl)
        pv.addLayout(pf)
        lay.addWidget(perf_box)

        # Capture & OCR settings
        ocr_box = QGroupBox("OCR & Active Window Gating")
        of = QFormLayout(ocr_box)

        self._roblox_only_chk = QCheckBox("Only read OCR when Roblox is active")
        self._roblox_only_chk.setToolTip(
            "When checked, OCR pauses completely (0% OCR CPU) whenever Roblox is not your foreground window."
        )
        self._roblox_only_chk.toggled.connect(self._on_settings_changed)
        of.addRow(self._roblox_only_chk)

        self._engine_combo = QComboBox()
        self._engine_combo.addItems([
            "Auto (Windows Native OCR)",
            "Windows Native OCR (~5 ms, low RAM)",
            "RapidOCR ONNX (Fallback)",
        ])
        self._engine_combo.currentIndexChanged.connect(self._on_settings_changed)
        of.addRow("OCR Engine:", self._engine_combo)

        self._prep_mode_combo = QComboBox()
        self._prep_mode_combo.addItems(["Raw Upscale (Recommended)", "Soft Invert"])
        self._prep_mode_combo.currentIndexChanged.connect(self._on_settings_changed)
        of.addRow("Preprocess:", self._prep_mode_combo)

        self._scale_spin = QDoubleSpinBox()
        self._scale_spin.setRange(1.0, 3.5)
        self._scale_spin.setSingleStep(0.5)
        self._scale_spin.valueChanged.connect(self._on_settings_changed)
        of.addRow("Upscale Factor:", self._scale_spin)

        lay.addWidget(ocr_box)

        # Filtering & Auto-Save
        filt_box = QGroupBox("Route Filtering & Glitch Rejection")
        ff = QFormLayout(filt_box)

        self._min_move_spin = QDoubleSpinBox()
        self._min_move_spin.setRange(0.0, 10.0)
        self._min_move_spin.setSingleStep(0.1)
        self._min_move_spin.setSuffix(" studs")
        self._min_move_spin.valueChanged.connect(self._on_settings_changed)
        ff.addRow("Min Move Jitter:", self._min_move_spin)

        self._max_speed_spin = QDoubleSpinBox()
        self._max_speed_spin.setRange(10.0, 2000.0)
        self._max_speed_spin.setSingleStep(10.0)
        self._max_speed_spin.setSuffix(" studs/s")
        self._max_speed_spin.setToolTip(
            "Rejects single-frame OCR jumps faster than this speed (normal Roblox walk=16, sprint=24-35)."
        )
        self._max_speed_spin.valueChanged.connect(self._on_settings_changed)
        ff.addRow("Max Speed Limit:", self._max_speed_spin)

        self._repair_zero_chk = QCheckBox("Auto-repair Roblox slashed '0' misread as '9'")
        self._repair_zero_chk.setToolTip(
            "Fixes ±9 and ±90 stud glitches caused by Roblox's slashed-zero debug font."
        )
        self._repair_zero_chk.toggled.connect(self._on_settings_changed)
        ff.addRow(self._repair_zero_chk)

        self._confirm_frames_spin = QSpinBox()
        self._confirm_frames_spin.setRange(1, 6)
        self._confirm_frames_spin.setSuffix(" frames")
        self._confirm_frames_spin.setToolTip("Consecutive frames needed to confirm a genuine Roblox teleport.")
        self._confirm_frames_spin.valueChanged.connect(self._on_settings_changed)
        ff.addRow("Teleport Confirm:", self._confirm_frames_spin)

        self._autosave_chk = QCheckBox("Auto-save recorded route on close / clear")
        self._autosave_chk.toggled.connect(self._on_settings_changed)
        ff.addRow(self._autosave_chk)

        lay.addWidget(filt_box)

        # Diagnostic & Session Logs card
        log_box = QGroupBox("Diagnostic & Session Logs (./logs)")
        log_v = QVBoxLayout(log_box)
        log_hint = QLabel(
            "Saves a human-readable log (latest.log) and a detailed diagnostic log "
            "(latest_diagnostic.jsonl) you can share when troubleshooting."
        )
        log_hint.setWordWrap(True)
        log_hint.setStyleSheet("color: #94A3B8; font-size: 11px;")
        log_v.addWidget(log_hint)
        log_row = QHBoxLayout()
        b_open_logs = QPushButton("Open Logs Folder")
        b_open_logs.clicked.connect(self._open_logs_folder)
        b_open_human = QPushButton("View Readable Log")
        b_open_human.clicked.connect(self._open_readable_log)
        log_row.addWidget(b_open_logs)
        log_row.addWidget(b_open_human)
        log_v.addLayout(log_row)
        lay.addWidget(log_box)

        # Hotkeys reference card
        hk_box = QGroupBox("Global Hotkeys (Anti-Cheat Safe)")
        hk_v = QVBoxLayout(hk_box)
        hk_lbl = QLabel(
            "Ctrl + Shift + M  —  Toggle Minimap Overlay\n"
            "Ctrl + Shift + L  —  Lock / Unlock Minimap (Click-Through)\n"
            "Ctrl + Shift + R  —  Start / Pause Route Scanning\n"
            "Ctrl + Shift + W  —  Drop Waypoint at Current Position"
        )
        hk_lbl.setFont(QFont("Consolas", 9))
        hk_lbl.setStyleSheet("color: #CBD5E1;")
        hk_v.addWidget(hk_lbl)
        lay.addWidget(hk_box)

        lay.addStretch(1)
        scroll.setWidget(inner)
        return scroll

    # ------------------------------------------------------------------ Config sync

    def _sync_ui_from_config(self) -> None:
        self._loading_ui = True
        cfg = self._config
        mm = cfg.minimap

        self._minimap_btn.setChecked(mm.enabled)
        self._lock_minimap_btn.setChecked(mm.locked)
        self._lock_minimap_btn.setText("Locked" if mm.locked else "Unlocked")

        color_map = {"elevation": 0, "speed": 1, "solid": 2}
        self._color_combo.setCurrentIndex(color_map.get(cfg.viewer_color_mode, 0))
        self._view_2d.set_color_mode(cfg.viewer_color_mode)
        self._view_3d.set_color_mode(cfg.viewer_color_mode)

        self._set_view_mode(cfg.viewer_view_mode)

        # Minimap tab
        self._mm_enable_chk.setChecked(mm.enabled)
        self._mm_lock_chk.setChecked(mm.locked)
        self._mm_roblox_only_chk.setChecked(mm.only_when_roblox_active)
        self._mm_autofit_chk.setChecked(mm.auto_fit)
        self._mm_follow_chk.setChecked(mm.follow_player)
        self._mm_zoom_slider.setValue(int(round(mm.zoom * 100)))
        self._mm_opacity_slider.setValue(int(round(mm.opacity * 100)))
        self._mm_color_combo.setCurrentIndex(color_map.get(mm.color_mode, 0))
        self._mm_grid_chk.setChecked(mm.show_grid)
        self._mm_coords_chk.setChecked(mm.show_coords)
        self._mm_trail_chk.setChecked(mm.show_trail_only)
        self._mm_trail_spin.setValue(int(round(mm.trail_seconds)))

        # Settings tab
        self._prof_ultra.setChecked(cfg.performance_profile == "ultra_light")
        self._prof_bal.setChecked(cfg.performance_profile == "balanced")
        self._prof_high.setChecked(cfg.performance_profile == "high_speed")
        self._poll_hz_slider.setValue(int(round(cfg.poll_hz)))
        self._poll_hz_lbl.setText(f"{int(round(cfg.poll_hz))} Hz")
        self._roblox_only_chk.setChecked(cfg.only_when_roblox_active)

        eng_map = {"auto": 0, "winrt": 1, "rapidocr": 2}
        self._engine_combo.setCurrentIndex(eng_map.get(cfg.ocr_engine, 0))
        opt_map = {"balanced": 0, "max_fps": 1, "off": 2}
        self._opt_combo.setCurrentIndex(opt_map.get(cfg.render_optimization, 0))
        self._apply_render_optimization(cfg.render_optimization)
        self._prep_mode_combo.setCurrentIndex(0 if cfg.preprocess_mode == "raw" else 1)
        self._scale_spin.setValue(cfg.preprocess_scale)
        self._min_move_spin.setValue(cfg.min_move_studs)
        self._max_speed_spin.setValue(cfg.max_speed_studs_s)
        self._repair_zero_chk.setChecked(cfg.repair_slashed_zero)
        self._confirm_frames_spin.setValue(cfg.spike_confirm_frames)
        self._autosave_chk.setChecked(cfg.auto_save_routes)

        self._update_region_label()
        self._loading_ui = False

    def _update_region_label(self) -> None:
        r = self._config.region
        anchor = "Roblox-relative" if r.relative_to_roblox else "Absolute screen"
        self._region_info_lbl.setText(f"Region: ({r.left}, {r.top})  {r.width}x{r.height} px  [{anchor}]")

    # ------------------------------------------------------------------ View Mode

    def _set_view_mode(self, mode: str) -> None:
        self._config.viewer_view_mode = mode
        self._btn_2d.setChecked(mode == "2d")
        self._btn_3d.setChecked(mode == "3d")
        self._btn_split.setChecked(mode == "split")

        # Detach from previous parent layouts safely
        self._view_2d.setParent(None)
        self._view_3d.setParent(None)

        if mode == "2d":
            self._page_2d_lay.addWidget(self._view_2d)
            self._view_stack.setCurrentWidget(self._page_2d)
        elif mode == "3d":
            self._page_3d_lay.addWidget(self._view_3d)
            self._view_stack.setCurrentWidget(self._page_3d)
        else:
            self._split_container.addWidget(self._view_2d)
            self._split_container.addWidget(self._view_3d)
            self._split_container.setSizes([500, 500])
            self._view_stack.setCurrentWidget(self._split_container)

        self._view_2d.show()
        self._view_3d.show()
        save_config(self._config)

    def _on_color_mode_changed(self, idx: int) -> None:
        if getattr(self, "_loading_ui", False):
            return
        mode = ["elevation", "speed", "solid"][max(0, min(2, idx))]
        self._config.viewer_color_mode = mode
        self._view_2d.set_color_mode(mode)
        self._view_3d.set_color_mode(mode)
        save_config(self._config)

    # ------------------------------------------------------------------ OCR & Capture Signals

    def _toggle_scan_clicked(self) -> None:
        self._scanning = not self._scanning
        self._scan_btn.setChecked(self._scanning)
        self._scan_btn.setText("● Scanning" if self._scanning else "❚❚ Paused")
        self._logger.info("toggle_scan", f"Scanning {'resumed' if self._scanning else 'paused'} by user")
        self._worker.set_recording(self._scanning)

    def _on_coord_received(
        self, x: float, y: float, z: float, is_teleport: bool, raw_text: str, latency_ms: float
    ) -> None:
        self._last_live_xyz = (x, y, z)
        self._lbl_x[1].setText(f"{x:.2f}")
        self._lbl_y[1].setText(f"{y:.2f}")
        self._lbl_z[1].setText(f"{z:.2f}")

        pt = self._active_route.add_sample(
            x,
            y,
            z,
            min_move_studs=self._config.min_move_studs,
            is_teleport=is_teleport,
        )
        if pt is not None:
            self._views_dirty = True
            self._stats_dirty = True

    def _flush_dirty_ui(self) -> None:
        if self._views_dirty:
            self._views_dirty = False
            self._sync_scrubber_bounds(follow_live=not self._playing)
            self._refresh_views(visible_only=True)
        if self._stats_dirty:
            self._stats_tick_counter += 1
            # Update stats panel at ~4 Hz during live recording to save CPU
            if self._stats_tick_counter >= 4:
                self._stats_tick_counter = 0
                self._stats_dirty = False
                self._refresh_stats()

    def _on_telemetry_updated(
        self,
        status: str,
        roblox_active: bool,
        fg_proc: str,
        actual_hz: float,
        latency_ms: float,
        cpu_pct: float,
        ram_mb: float,
        engine_name: str,
    ) -> None:
        self._status_pill.setText(status)
        if status.startswith("Tracking"):
            self._status_pill.setStyleSheet(
                "QLabel { background: #0B2E22; color: #4ADE80; border: 1px solid #166534; "
                "border-radius: 10px; padding: 4px 10px; font-weight: 700; }"
            )
        elif status == "Paused":
            self._status_pill.setStyleSheet(
                "QLabel { background: #1E293B; color: #94A3B8; border: 1px solid #334155; "
                "border-radius: 10px; padding: 4px 10px; font-weight: 700; }"
            )
        else:
            self._status_pill.setStyleSheet(
                "QLabel { background: #2D2212; color: #FBBF24; border: 1px solid #92400E; "
                "border-radius: 10px; padding: 4px 10px; font-weight: 700; }"
            )

        self._perf_pill.setText(
            f"OCR: {actual_hz:.1f} Hz | {latency_ms:.1f} ms | CPU: {cpu_pct:.1f}% | RAM: {ram_mb:.0f} MB"
        )
        self._perf_pill.setToolTip(f"Active engine: {engine_name} | Foreground process: {fg_proc}")
        self._minimap.set_roblox_active(roblox_active, status)

    def _on_preview_updated(self, qimg: QImage, raw_text: str, note: str) -> None:
        pix = QPixmap.fromImage(qimg)
        scaled = pix.scaled(
            self._preview_img_lbl.width() - 6,
            self._preview_img_lbl.height() - 6,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self._preview_img_lbl.setPixmap(scaled)
        short = raw_text[:95] if raw_text else "(empty)"
        self._preview_ocr_lbl.setText(f"{note}\nRaw: {short}")

    # ------------------------------------------------------------------ Region Selector

    def _open_region_selector(self) -> None:
        # Pause scanning briefly while user picks region
        was_scanning = self._scanning
        if was_scanning:
            self._worker.set_recording(False)

        self._selector_overlay = RegionSelectorOverlay(
            initial_region=self._config.region,
            ocr_pref=self._config.ocr_engine,
        )

        def on_selected(reg: RegionRect) -> None:
            self._config.region = reg
            save_config(self._config)
            self._update_region_label()
            self._logger.info(
                "region_selected",
                f"OCR region updated -> ({reg.left}, {reg.top}) {reg.width}x{reg.height} relative={reg.relative_to_roblox}",
                data=asdict(reg),
            )
            self._worker.update_config(self._config)
            self._worker.reset_spike_filter()
            if was_scanning:
                self._worker.set_recording(True)

        def on_cancelled() -> None:
            if was_scanning:
                self._worker.set_recording(True)

        self._selector_overlay.region_selected.connect(on_selected)
        self._selector_overlay.cancelled.connect(on_cancelled)
        self._selector_overlay.show()
        self._selector_overlay.raise_()
        self._selector_overlay.activateWindow()

    # ------------------------------------------------------------------ Minimap Controls

    def _on_minimap_toggled(self, checked: bool) -> None:
        self._config.minimap.enabled = checked
        self._loading_ui = True
        self._mm_enable_chk.setChecked(checked)
        self._loading_ui = False
        self._minimap.apply_config(self._config.minimap)
        save_config(self._config)

    def _on_lock_toggled(self, locked: bool) -> None:
        self._config.minimap.locked = locked
        self._lock_minimap_btn.setText("Locked" if locked else "Unlocked")
        self._loading_ui = True
        self._mm_lock_chk.setChecked(locked)
        self._loading_ui = False
        self._minimap.set_locked(locked)
        save_config(self._config)

    def _toggle_minimap_hotkey(self) -> None:
        new_state = not self._config.minimap.enabled
        self._minimap_btn.setChecked(new_state)
        self._on_minimap_toggled(new_state)

    def _toggle_lock_hotkey(self) -> None:
        new_state = not self._config.minimap.locked
        self._lock_minimap_btn.setChecked(new_state)
        self._on_lock_toggled(new_state)

    def _on_minimap_settings_changed(self) -> None:
        if getattr(self, "_loading_ui", False):
            return
        mm = self._config.minimap
        mm.enabled = self._mm_enable_chk.isChecked()
        mm.locked = self._mm_lock_chk.isChecked()
        mm.only_when_roblox_active = self._mm_roblox_only_chk.isChecked()
        mm.auto_fit = self._mm_autofit_chk.isChecked()
        mm.follow_player = self._mm_follow_chk.isChecked()
        mm.zoom = self._mm_zoom_slider.value() / 100.0
        mm.opacity = self._mm_opacity_slider.value() / 100.0
        mm.color_mode = ["elevation", "speed", "solid"][max(0, min(2, self._mm_color_combo.currentIndex()))]
        mm.show_grid = self._mm_grid_chk.isChecked()
        mm.show_coords = self._mm_coords_chk.isChecked()
        mm.show_trail_only = self._mm_trail_chk.isChecked()
        mm.trail_seconds = float(self._mm_trail_spin.value())

        self._minimap_btn.setChecked(mm.enabled)
        self._lock_minimap_btn.setChecked(mm.locked)
        self._lock_minimap_btn.setText("Locked" if mm.locked else "Unlocked")
        self._minimap.apply_config(mm)
        save_config(self._config)

    def _on_minimap_geometry_changed(self, x: int, y: int, w: int, h: int) -> None:
        self._config.minimap.x = x
        self._config.minimap.y = y
        self._config.minimap.width = w
        self._config.minimap.height = h
        save_config(self._config)

    def _reset_minimap_geometry(self) -> None:
        self._config.minimap.x = 36
        self._config.minimap.y = 80
        self._config.minimap.width = 280
        self._config.minimap.height = 280
        self._minimap.apply_config(self._config.minimap)
        save_config(self._config)

    # ------------------------------------------------------------------ Settings Controls

    def _apply_perf_profile(self, profile: str) -> None:
        self._config.apply_profile(profile)
        self._sync_ui_from_config()
        self._worker.update_config(self._config)
        save_config(self._config)

    def _on_settings_changed(self) -> None:
        if getattr(self, "_loading_ui", False):
            return
        cfg = self._config
        hz = float(self._poll_hz_slider.value())
        cfg.poll_hz = hz
        self._poll_hz_lbl.setText(f"{int(hz)} Hz")
        if int(hz) == 5:
            cfg.performance_profile = "ultra_light"
        elif int(hz) == 12:
            cfg.performance_profile = "balanced"
        elif int(hz) == 25:
            cfg.performance_profile = "high_speed"
        else:
            cfg.performance_profile = "custom"
        self._prof_ultra.setChecked(cfg.performance_profile == "ultra_light")
        self._prof_bal.setChecked(cfg.performance_profile == "balanced")
        self._prof_high.setChecked(cfg.performance_profile == "high_speed")

        cfg.only_when_roblox_active = self._roblox_only_chk.isChecked()
        cfg.ocr_engine = ["auto", "winrt", "rapidocr"][max(0, min(2, self._engine_combo.currentIndex()))]
        cfg.render_optimization = ["balanced", "max_fps", "off"][max(0, min(2, self._opt_combo.currentIndex()))]
        self._apply_render_optimization(cfg.render_optimization)
        cfg.preprocess_mode = "raw" if self._prep_mode_combo.currentIndex() == 0 else "soft_inv"
        cfg.preprocess_scale = float(self._scale_spin.value())
        cfg.min_move_studs = float(self._min_move_spin.value())
        cfg.max_speed_studs_s = float(self._max_speed_spin.value())
        cfg.repair_slashed_zero = self._repair_zero_chk.isChecked()
        cfg.spike_confirm_frames = int(self._confirm_frames_spin.value())
        cfg.auto_save_routes = self._autosave_chk.isChecked()

        self._worker.update_config(cfg)
        save_config(cfg)

    def _apply_render_optimization(self, mode: str) -> None:
        self._view_2d.set_optimization_mode(mode)
        self._view_3d.set_optimization_mode(mode)
        self._minimap.set_optimization_mode(mode)
        if mode == "max_fps":
            self._ui_flush_timer.setInterval(90)
            self._opt_desc_lbl.setText(
                "Aggressive LOD (~550 pts in 2D/3D, ~220 on Minimap), no glow or 3D drop-lines, "
                "and fast lines above 1k pts. Raw saved data is never reduced."
            )
        elif mode == "off":
            self._ui_flush_timer.setInterval(50)
            self._opt_desc_lbl.setText(
                "Draws every single recorded point (with fast batched paths + glow). "
                "Best for close-up inspection; may use more CPU above 10,000+ points."
            )
        else:
            self._ui_flush_timer.setInterval(50)
            self._opt_desc_lbl.setText(
                "Smart LOD (~1,200 pts in 2D/3D, ~400 on Minimap) with batched paths. "
                "Smooth at 10,000+ pts with virtually identical visuals; 100% raw points still saved."
            )

    # ------------------------------------------------------------------ Waypoints

    def _on_wp_color_combo_changed(self, idx: int) -> None:
        chex = self._wp_color_combo.itemData(idx)
        if chex:
            self._wp_custom_color = str(chex)

    def _pick_wp_custom_color(self) -> None:
        col = QColorDialog.getColor(QColor(self._wp_custom_color), self, "Choose Waypoint Color")
        if col.isValid():
            self._wp_custom_color = col.name()
            self._wp_pick_color_btn.setStyleSheet(
                f"QPushButton {{ background: {self._wp_custom_color}; color: #0F172A; font-weight: 700; }}"
            )

    def _drop_waypoint_at_current(self) -> None:
        xyz = self._last_live_xyz
        if xyz is None and self._active_route.points:
            lp = self._active_route.points[-1]
            xyz = (lp.x, lp.y, lp.z)
        if xyz is None:
            QMessageBox.information(
                self,
                "Drop Waypoint",
                "No live coordinate read yet. Focus Roblox to read your position, or enter a custom coordinate below.",
            )
            return
        self._create_waypoint(xyz[0], xyz[1], xyz[2])

    def _add_waypoint_custom(self) -> None:
        self._create_waypoint(
            self._wp_x_spin.value(),
            self._wp_y_spin.value(),
            self._wp_z_spin.value(),
        )

    def _create_waypoint(self, x: float, y: float, z: float) -> None:
        raw_name = self._wp_name_edit.text().strip()
        name = raw_name or f"WP #{len(self._waypoints) + 1}"
        persistent = self._wp_stay_chk.isChecked()
        wp = Waypoint.create(
            name=name,
            x=x,
            y=y,
            z=z,
            color=self._wp_custom_color,
            persistent=persistent,
        )
        self._waypoints.append(wp)
        self._wp_name_edit.clear()
        if persistent:
            save_persistent_waypoints(self._waypoints)
        self._rebuild_waypoints_list()
        self._refresh_views()

    def _rebuild_waypoints_list(self) -> None:
        self._wp_list.blockSignals(True)
        self._wp_list.clear()
        for idx, wp in enumerate(self._waypoints):
            tag = "STAY" if wp.persistent else "TEMP"
            label = f"{wp.name}  [{tag}]  ({wp.x:.1f}, {wp.y:.1f}, {wp.z:.1f})"
            item = QListWidgetItem(_make_swatch_icon(wp.color), label)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if wp.visible else Qt.CheckState.Unchecked)
            item.setData(Qt.ItemDataRole.UserRole, idx)
            self._wp_list.addItem(item)
        self._wp_list.blockSignals(False)

    def _on_wp_item_changed(self, item: QListWidgetItem) -> None:
        idx = item.data(Qt.ItemDataRole.UserRole)
        if idx is not None and 0 <= idx < len(self._waypoints):
            self._waypoints[idx].visible = item.checkState() == Qt.CheckState.Checked
            if self._waypoints[idx].persistent:
                save_persistent_waypoints(self._waypoints)
            self._refresh_views()

    def _toggle_selected_wp_persistence(self) -> None:
        row = self._wp_list.currentRow()
        if 0 <= row < len(self._waypoints):
            self._waypoints[row].persistent = not self._waypoints[row].persistent
            save_persistent_waypoints(self._waypoints)
            self._rebuild_waypoints_list()
            self._wp_list.setCurrentRow(row)
            self._refresh_views()

    def _edit_selected_wp(self) -> None:
        row = self._wp_list.currentRow()
        if not (0 <= row < len(self._waypoints)):
            return
        wp = self._waypoints[row]
        new_name, ok = QInputDialog.getText(self, "Rename Waypoint", "Waypoint name:", text=wp.name)
        if ok and new_name.strip():
            wp.name = new_name.strip()
        col = QColorDialog.getColor(QColor(wp.color), self, "Pick Waypoint Color (Cancel to keep)")
        if col.isValid():
            wp.color = col.name()
        if wp.persistent:
            save_persistent_waypoints(self._waypoints)
        self._rebuild_waypoints_list()
        self._wp_list.setCurrentRow(row)
        self._refresh_views()

    def _delete_selected_wp(self) -> None:
        row = self._wp_list.currentRow()
        if 0 <= row < len(self._waypoints):
            was_pers = self._waypoints[row].persistent
            self._waypoints.pop(row)
            if was_pers:
                save_persistent_waypoints(self._waypoints)
            self._rebuild_waypoints_list()
            self._refresh_views()

    def _clear_temporary_waypoints(self) -> None:
        self._waypoints = [w for w in self._waypoints if w.persistent]
        self._rebuild_waypoints_list()
        self._refresh_views()

    def _clear_all_waypoints(self) -> None:
        if not self._waypoints:
            return
        has_pers = any(w.persistent for w in self._waypoints)
        if has_pers:
            ans = QMessageBox.question(
                self,
                "Clear All Waypoints",
                "Delete ALL waypoints, including Persistent (Stay) waypoints?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return
        self._waypoints.clear()
        save_persistent_waypoints(self._waypoints)
        self._rebuild_waypoints_list()
        self._refresh_views()

    # ------------------------------------------------------------------ Routes & Compare

    def _on_route_name_edited(self, text: str) -> None:
        self._active_route.name = text.strip() or "Untitled Route"

    def _new_clear_route(self) -> None:
        if self._config.auto_save_routes and len(self._active_route.points) >= 5 and not self._active_route.file_path:
            try:
                out = ROUTES_DIR / f"{_safe_filename(self._active_route.name)}.json"
                self._active_route.save_json(out)
                self._refresh_saved_routes_list()
            except Exception:
                pass
        self._playing = False
        self._scrub_timer.stop()
        self._play_btn.setText("▶ Replay")
        cleared_pts = len(self._active_route.points)
        self._active_route.clear()
        self._logger.info("clear_route", f"Route cleared ({cleared_pts} points removed)")
        # Clear temporary waypoints while keeping persistent ("Stay") waypoints
        self._waypoints = [w for w in self._waypoints if w.persistent]
        self._rebuild_waypoints_list()
        self._route_name_edit.setText(self._active_route.name)
        self._worker.reset_spike_filter()
        self._sync_scrubber_bounds(follow_live=True)
        self._refresh_views()
        self._refresh_stats()

    def _clean_active_route_spikes(self) -> None:
        if len(self._active_route.points) < 2:
            return
        repaired, removed = self._active_route.clean_spikes(
            max_speed_studs_s=self._config.max_speed_studs_s,
            confirm_frames=self._config.spike_confirm_frames,
            repair_slashed_zero=self._config.repair_slashed_zero,
        )
        self._sync_scrubber_bounds(follow_live=True)
        self._view_2d.fit_to_routes()
        self._view_3d.fit_to_routes()
        self._refresh_views()
        self._refresh_stats()
        QMessageBox.information(
            self,
            "Spikes Cleaned",
            f"Repaired {repaired} slashed-zero (9→0) readings and removed {removed} impossible spikes.",
        )

    def _save_active_json(self) -> None:
        if not self._active_route.points:
            QMessageBox.information(self, "Save Route", "No points recorded yet.")
            return
        default_path = ROUTES_DIR / f"{_safe_filename(self._active_route.name)}.json"
        file_path, _ = QFileDialog.getSaveFileName(
            self, "Save Route (JSON)", str(default_path), "Route JSON (*.json)"
        )
        if file_path:
            self._active_route.save_json(Path(file_path))
            self._refresh_saved_routes_list()

    def _export_active_csv(self) -> None:
        if not self._active_route.points:
            QMessageBox.information(self, "Export CSV", "No points recorded yet.")
            return
        default_path = ROUTES_DIR / f"{_safe_filename(self._active_route.name)}.csv"
        file_path, _ = QFileDialog.getSaveFileName(
            self, "Export Route (CSV)", str(default_path), "CSV File (*.csv)"
        )
        if file_path:
            self._active_route.save_csv(Path(file_path))

    def _load_compare_dialog(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self, "Load Route(s) to Compare", str(ROUTES_DIR), "Route Files (*.json *.csv)"
        )
        for fp in files:
            self._add_compare_file(Path(fp))

    def _add_compare_file(self, path: Path) -> None:
        try:
            col = COMPARISON_PALETTE[self._color_palette_idx % len(COMPARISON_PALETTE)]
            self._color_palette_idx += 1
            route = RouteSession.load_file(path, color=col)
            route.color = col
            self._compare_routes.append(route)
            self._rebuild_compare_list()
            self._refresh_views()
        except Exception as exc:
            QMessageBox.warning(self, "Load Error", f"Could not load {path.name}:\n{exc}")

    def _rebuild_compare_list(self) -> None:
        self._compare_list.blockSignals(True)
        self._compare_list.clear()
        for idx, route in enumerate(self._compare_routes):
            st = route.compute_stats()
            label = f"{route.name}  ({st.point_count} pts, {st.distance_3d:.0f} studs)"
            item = QListWidgetItem(_make_swatch_icon(route.color), label)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if route.visible else Qt.CheckState.Unchecked)
            item.setData(Qt.ItemDataRole.UserRole, idx)
            self._compare_list.addItem(item)
        self._compare_list.blockSignals(False)

    def _on_compare_item_changed(self, item: QListWidgetItem) -> None:
        idx = item.data(Qt.ItemDataRole.UserRole)
        if idx is not None and 0 <= idx < len(self._compare_routes):
            self._compare_routes[idx].visible = item.checkState() == Qt.CheckState.Checked
            self._refresh_views()

    def _promote_compare_to_active(self) -> None:
        row = self._compare_list.currentRow()
        if row < 0 or row >= len(self._compare_routes):
            return
        selected = self._compare_routes.pop(row)
        self._active_route = selected
        self._route_name_edit.setText(self._active_route.name)
        self._rebuild_compare_list()
        self._sync_scrubber_bounds(follow_live=True)
        self._view_2d.fit_to_routes()
        self._view_3d.fit_to_routes()
        self._refresh_views()
        self._refresh_stats()

    def _remove_selected_compare(self) -> None:
        row = self._compare_list.currentRow()
        if 0 <= row < len(self._compare_routes):
            self._compare_routes.pop(row)
            self._rebuild_compare_list()
            self._refresh_views()

    def _refresh_saved_routes_list(self) -> None:
        ROUTES_DIR.mkdir(parents=True, exist_ok=True)
        self._saved_list.clear()
        files = sorted(
            [p for p in ROUTES_DIR.iterdir() if p.suffix.lower() in (".json", ".csv")],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for p in files:
            item = QListWidgetItem(p.name)
            item.setData(Qt.ItemDataRole.UserRole, str(p))
            self._saved_list.addItem(item)

    def _add_selected_saved_to_overlay(self) -> None:
        item = self._saved_list.currentItem()
        if item is not None:
            self._add_compare_file(Path(item.data(Qt.ItemDataRole.UserRole)))

    def _on_saved_route_double_clicked(self, item: QListWidgetItem) -> None:
        path = Path(item.data(Qt.ItemDataRole.UserRole))
        try:
            route = RouteSession.load_file(path)
            self._active_route = route
            self._route_name_edit.setText(route.name)
            self._sync_scrubber_bounds(follow_live=True)
            self._view_2d.fit_to_routes()
            self._view_3d.fit_to_routes()
            self._refresh_views()
            self._refresh_stats()
        except Exception as exc:
            QMessageBox.warning(self, "Load Error", f"Failed to open route:\n{exc}")

    def _open_routes_folder(self) -> None:
        ROUTES_DIR.mkdir(parents=True, exist_ok=True)
        os.startfile(str(ROUTES_DIR))

    def _open_logs_folder(self) -> None:
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        os.startfile(str(LOGS_DIR))

    def _open_readable_log(self) -> None:
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        if self._logger.latest_human_path.exists():
            os.startfile(str(self._logger.latest_human_path))
        else:
            os.startfile(str(LOGS_DIR))

    # ------------------------------------------------------------------ Playback Scrubber

    def _sync_scrubber_bounds(self, follow_live: bool = True) -> None:
        n = len(self._active_route.points)
        self._scrub_slider.blockSignals(True)
        self._scrub_slider.setMaximum(max(0, n - 1))
        if follow_live or n <= 1:
            self._scrub_slider.setValue(max(0, n - 1))
            self._view_2d.set_scrub_index(None)
            self._view_3d.set_scrub_index(None)
            self._scrub_lbl.setText(f"Full ({n} pts)" if n else "Full Route")
        self._scrub_slider.blockSignals(False)

    def _on_scrub_slider_changed(self, value: int) -> None:
        n = len(self._active_route.points)
        if n == 0:
            return
        if value >= n - 1:
            self._view_2d.set_scrub_index(None)
            self._view_3d.set_scrub_index(None)
            self._scrub_lbl.setText(f"Full ({n} pts)")
            self._refresh_stats(None)
        else:
            self._view_2d.set_scrub_index(value)
            self._view_3d.set_scrub_index(value)
            pt = self._active_route.points[value]
            self._scrub_lbl.setText(f"{_format_duration(pt.t)}  ({value + 1}/{n})")
            self._refresh_stats(value)

    def _reset_scrub_to_full(self) -> None:
        self._playing = False
        self._scrub_timer.stop()
        self._play_btn.setText("▶ Replay")
        self._sync_scrubber_bounds(follow_live=True)
        self._refresh_stats(None)

    def _toggle_playback(self) -> None:
        n = len(self._active_route.points)
        if n < 2:
            return
        if self._playing:
            self._playing = False
            self._scrub_timer.stop()
            self._play_btn.setText("▶ Replay")
        else:
            if self._scrub_slider.value() >= n - 1:
                self._scrub_slider.setValue(0)
            self._playing = True
            self._play_btn.setText("❚❚ Pause")
            self._scrub_timer.start()

    def _on_playback_speed_changed(self, text: str) -> None:
        try:
            self._playback_speed = float(text.replace("x", ""))
        except ValueError:
            self._playback_speed = 1.0

    def _on_scrub_tick(self) -> None:
        n = len(self._active_route.points)
        if n < 2:
            self._reset_scrub_to_full()
            return
        step = max(1, int(round(self._playback_speed)))
        nxt = self._scrub_slider.value() + step
        if nxt >= n - 1:
            self._scrub_slider.setValue(n - 1)
            self._playing = False
            self._scrub_timer.stop()
            self._play_btn.setText("▶ Replay")
        else:
            self._scrub_slider.setValue(nxt)

    # ------------------------------------------------------------------ Refresh helpers

    def _refresh_views(self, visible_only: bool = False) -> None:
        if not visible_only or self._view_2d.isVisible():
            self._view_2d.set_waypoints(self._waypoints)
            self._view_2d.set_routes(self._active_route, self._compare_routes)
        if not visible_only or self._view_3d.isVisible():
            self._view_3d.set_waypoints(self._waypoints)
            self._view_3d.set_routes(self._active_route, self._compare_routes)
        if not visible_only or self._minimap.isVisible():
            self._minimap.set_waypoints(self._waypoints)
            self._minimap.set_routes(self._active_route, self._compare_routes)

    def _refresh_stats(self, up_to_index: Optional[int] = None) -> None:
        st = self._active_route.compute_stats(up_to_index)
        self._stat_labels["points"].setText(f"{st.point_count:,}")
        self._stat_labels["duration"].setText(_format_duration(st.duration_sec))
        self._stat_labels["dist2d"].setText(f"{st.distance_2d:.1f} studs")
        self._stat_labels["dist3d"].setText(f"{st.distance_3d:.1f} studs")
        self._stat_labels["cur_spd"].setText(f"{st.current_speed:.1f} studs/s")
        self._stat_labels["avg_spd"].setText(f"{st.avg_speed:.1f} studs/s")
        self._stat_labels["max_spd"].setText(f"{st.max_speed:.1f} studs/s")
        if st.point_count > 0:
            self._stat_labels["elev_range"].setText(f"{st.min_y:.1f} .. {st.max_y:.1f}")
        else:
            self._stat_labels["elev_range"].setText("—")
        self._stat_labels["elev_gain"].setText(f"+{st.elevation_gain:.1f} studs")
