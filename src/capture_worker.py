"""Background OCR capture thread with Roblox focus gating and frame-diff skipping."""

from __future__ import annotations

import os
import threading
import time
from typing import Optional

import cv2
import mss
import numpy as np
import psutil
from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QImage

from src.config import AppConfig
from src.coord_parser import SpikeFilter, parse_roblox_coords
from src.ocr_engine import OcrManager
from src.window_monitor import get_foreground_info, get_window_rect


class CaptureWorker(QThread):
    """
    Captures the configured screen ROI and runs OCR at the target poll rate.

    Only reads OCR when Roblox is the active foreground window (unless disabled in settings).
    Skips OCR completely when pixels inside the ROI haven't changed (near-0% idle CPU).
    """

    # x, y, z, is_teleport, raw_text, latency_ms
    coord_received = Signal(float, float, float, bool, str, float)
    # status_text, roblox_active, fg_process, ocr_hz_actual, latency_ms, cpu_pct, ram_mb, engine_name
    telemetry_updated = Signal(str, bool, str, float, float, float, float, str)
    # preview_image, ocr_text, note
    preview_updated = Signal(QImage, str, str)

    def __init__(self, config: AppConfig, parent=None) -> None:
        super().__init__(parent)
        self._lock = threading.Lock()
        self._config = config
        self._running = False
        self._recording = True
        self._spike_filter = SpikeFilter(
            max_speed_studs_s=config.max_speed_studs_s,
            confirm_frames=config.spike_confirm_frames,
            repair_slashed_zero=config.repair_slashed_zero,
        )
        self._reset_filter_flag = False
        self._pending_engine: Optional[str] = None

    def update_config(self, config: AppConfig) -> None:
        with self._lock:
            self._config = config
            self._spike_filter.max_speed_studs_s = max(5.0, float(config.max_speed_studs_s))
            self._spike_filter.confirm_frames = max(1, int(config.spike_confirm_frames))
            self._spike_filter.repair_slashed_zero = bool(config.repair_slashed_zero)
            self._pending_engine = config.ocr_engine

    def set_recording(self, active: bool) -> None:
        with self._lock:
            self._recording = active

    def reset_spike_filter(self) -> None:
        with self._lock:
            self._reset_filter_flag = True

    def stop(self) -> None:
        self._running = False
        self.wait(2500)

    def run(self) -> None:
        self._running = True
        proc = psutil.Process(os.getpid())
        proc.cpu_percent(interval=None)  # prime cpu_percent

        with self._lock:
            init_engine = self._config.ocr_engine
        ocr = OcrManager(preference=init_engine)

        prev_gray: Optional[np.ndarray] = None
        last_telemetry_t = 0.0
        last_preview_t = 0.0
        last_latency_ms = 0.0
        last_raw_text = ""
        last_note = "Starting..."
        ocr_timestamps: list[float] = []

        try:
            with mss.mss() as sct:
                while self._running:
                    loop_start = time.perf_counter()

                    with self._lock:
                        cfg = self._config
                        recording = self._recording
                        if self._reset_filter_flag:
                            self._spike_filter.reset()
                            self._reset_filter_flag = False
                            prev_gray = None
                        if self._pending_engine is not None:
                            try:
                                ocr.set_preference(self._pending_engine)
                            except Exception:
                                pass
                            self._pending_engine = None

                    fg = get_foreground_info()
                    roblox_active = fg.is_roblox
                    now = time.perf_counter()

                    should_read = recording and (roblox_active or not cfg.only_when_roblox_active)

                    if not recording:
                        status_str = "Paused"
                        prev_gray = None
                    elif not should_read:
                        status_str = "Waiting for Roblox"
                        prev_gray = None
                    elif not cfg.region.is_valid():
                        status_str = "Select OCR Region"
                    else:
                        roblox_rect = get_window_rect(fg.hwnd) if roblox_active else None
                        mon = cfg.region.to_mss_dict(roblox_rect)

                        try:
                            raw_grab = sct.grab(mon)
                            frame_bgra = np.asarray(raw_grab)
                            frame_bgr = frame_bgra[:, :, :3]
                        except Exception as exc:
                            status_str = f"Capture error: {exc}"
                            frame_bgr = None

                        if frame_bgr is not None and frame_bgr.size > 0:
                            # Fast frame-diff check to avoid redundant OCR when stationary
                            gray_small = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
                            changed = True
                            if prev_gray is not None and prev_gray.shape == gray_small.shape:
                                diff = float(np.mean(cv2.absdiff(gray_small, prev_gray)))
                                if diff < 0.45:
                                    changed = False
                            prev_gray = gray_small

                            if changed:
                                res = ocr.recognize(
                                    frame_bgr,
                                    scale=cfg.preprocess_scale,
                                    mode=cfg.preprocess_mode,
                                )
                                last_latency_ms = res.latency_ms
                                last_raw_text = res.text.strip().replace("\n", " | ")
                                ocr_timestamps.append(now)

                                parsed = parse_roblox_coords(res.text)
                                if parsed is not None:
                                    accepted, rx, ry, rz, reason = self._spike_filter.accept(
                                        parsed.x, parsed.y, parsed.z, timestamp=now
                                    )
                                    if accepted:
                                        is_tp = reason == "teleport_confirmed"
                                        tag = " [0-fix]" if reason == "ok_repaired_0" else ""
                                        last_note = f"OK{tag} ({rx:.2f}, {ry:.2f}, {rz:.2f})"
                                        self.coord_received.emit(
                                            rx,
                                            ry,
                                            rz,
                                            is_tp,
                                            parsed.raw_text,
                                            res.latency_ms,
                                        )
                                        status_str = "Tracking Roblox" if roblox_active else "Tracking (Always Read)"
                                    else:
                                        last_note = f"Filtered {reason}"
                                        status_str = "Tracking (Spike filtered)"
                                else:
                                    last_note = "No (x, y, z) matched"
                                    status_str = "Scanning — no coords found"
                            else:
                                status_str = "Idle (stationary)"

                            # Emit preview thumbnail at ~4 Hz so UI stays crisp with minimal overhead
                            if now - last_preview_t >= 0.25:
                                last_preview_t = now
                                rgb = np.ascontiguousarray(cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB))
                                h, w = rgb.shape[:2]
                                qimg = QImage(rgb.data, w, h, w * 3, QImage.Format.Format_RGB888).copy()
                                self.preview_updated.emit(qimg, last_raw_text, last_note)

                    # Prune OCR timestamps older than 1.5s to measure actual OCR Hz
                    cutoff = now - 1.5
                    ocr_timestamps = [t for t in ocr_timestamps if t >= cutoff]
                    actual_hz = len(ocr_timestamps) / 1.5

                    # Emit telemetry every 0.35s
                    if now - last_telemetry_t >= 0.35:
                        last_telemetry_t = now
                        cpu_pct = proc.cpu_percent(interval=None) / max(1, psutil.cpu_count() or 1)
                        ram_mb = proc.memory_info().rss / (1024.0 * 1024.0)
                        self.telemetry_updated.emit(
                            status_str,
                            roblox_active,
                            fg.process_name or "None",
                            actual_hz,
                            last_latency_ms,
                            cpu_pct,
                            ram_mb,
                            ocr.engine_name,
                        )

                    # Sleep pacing: gentle when waiting/paused, precise when tracking
                    if not should_read:
                        time.sleep(0.10)
                    else:
                        target_period = 1.0 / max(1.0, min(60.0, float(cfg.poll_hz)))
                        elapsed = time.perf_counter() - loop_start
                        remaining = target_period - elapsed
                        if remaining > 0.002:
                            time.sleep(remaining)
        finally:
            ocr.close()
