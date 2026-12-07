"""Background OCR capture thread with Roblox focus gating, auto-recovery, and diagnostic logging."""

from __future__ import annotations

import os
import threading
import time
import traceback
from typing import Optional

import cv2
import mss
import numpy as np
import psutil
from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QImage

from src.app_logger import AppLogger
from src.config import AppConfig
from src.coord_parser import SpikeFilter, parse_roblox_coords
from src.ocr_engine import OcrManager
from src.window_monitor import get_foreground_info, get_window_rect


class CaptureWorker(QThread):
    """
    Captures the configured screen ROI and runs OCR at the target poll rate.

    Only reads OCR when Roblox is the active foreground window (unless disabled in settings).
    Uses ROI-size-independent pixel-change detection with periodic heartbeat + automatic
    preprocess fallback and OCR/capture self-recovery so it never gets stuck.
    """

    # x, y, z, is_teleport, raw_text, latency_ms
    coord_received = Signal(float, float, float, bool, str, float)
    # status_text, roblox_active, fg_process, ocr_hz_actual, latency_ms, cpu_pct, ram_mb, engine_name
    telemetry_updated = Signal(str, bool, str, float, float, float, float, str)
    # preview_image, ocr_text, note
    preview_updated = Signal(QImage, str, str)

    def __init__(self, config: AppConfig, parent=None, logger: Optional[AppLogger] = None) -> None:
        super().__init__(parent)
        self._lock = threading.Lock()
        self._config = config
        self._logger = logger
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

    def _log_info(self, event: str, msg: str, data: Optional[dict] = None) -> None:
        if self._logger is not None:
            self._logger.info(event, msg, data)

    def _log_warn(self, event: str, msg: str, data: Optional[dict] = None) -> None:
        if self._logger is not None:
            self._logger.warn(event, msg, data)

    def _log_error(self, event: str, msg: str, data: Optional[dict] = None) -> None:
        if self._logger is not None:
            self._logger.error(event, msg, data)

    def run(self) -> None:
        self._running = True
        proc = psutil.Process(os.getpid())
        proc.cpu_percent(interval=None)  # prime cpu_percent

        with self._lock:
            init_engine = self._config.ocr_engine
        ocr = OcrManager(preference=init_engine)
        self._log_info("worker_start", f"CaptureWorker started | OCR engine: {ocr.engine_name}")

        last_ocr_gray: Optional[np.ndarray] = None
        last_ocr_t = 0.0
        last_ocr_ok = True
        last_telemetry_t = 0.0
        last_preview_t = 0.0
        last_health_t = time.perf_counter()
        last_latency_ms = 0.0
        last_raw_text = ""
        last_note = "Starting..."
        ocr_timestamps: list[float] = []

        # Diagnostic state & counters
        prev_status = ""
        prev_roblox_active: Optional[bool] = None
        consecutive_misses = 0
        consecutive_black = 0
        consecutive_errors = 0
        last_fallback_log_t = 0.0
        health_grabs = 0
        health_ocr_runs = 0
        health_accepted = 0
        health_misses = 0
        health_spikes = 0
        health_fallbacks = 0
        health_resets = 0
        health_lat_sum = 0.0

        sct = mss.mss()
        try:
            while self._running:
                loop_start = time.perf_counter()

                with self._lock:
                    cfg = self._config
                    recording = self._recording
                    if self._reset_filter_flag:
                        self._spike_filter.reset()
                        self._reset_filter_flag = False
                        last_ocr_gray = None
                        last_ocr_ok = True
                        consecutive_misses = 0
                        self._log_info("filter_reset", "Spike filter and frame-diff reference reset")
                    if self._pending_engine is not None:
                        try:
                            ocr.set_preference(self._pending_engine)
                            self._log_info("engine_switch", f"OCR engine set to: {ocr.engine_name}")
                        except Exception as exc:
                            self._log_error("engine_switch_error", f"Failed to switch OCR engine: {exc}")
                        self._pending_engine = None

                fg = get_foreground_info()
                roblox_active = fg.is_roblox
                now = time.perf_counter()

                if prev_roblox_active is not None and roblox_active != prev_roblox_active:
                    self._log_info(
                        "focus_change",
                        f"Foreground window -> {'Roblox (' + (fg.process_name or '?') + ')' if roblox_active else (fg.process_name or 'None')} (title={fg.title!r})",
                        data={"roblox_active": roblox_active, "process": fg.process_name, "title": fg.title, "hwnd": fg.hwnd},
                    )
                prev_roblox_active = roblox_active

                should_read = recording and (roblox_active or not cfg.only_when_roblox_active)

                if not recording:
                    status_str = "Paused"
                    last_ocr_gray = None
                    last_ocr_ok = True
                elif not should_read:
                    status_str = "Waiting for Roblox"
                    last_ocr_gray = None
                    last_ocr_ok = True
                elif not cfg.region.is_valid():
                    status_str = "Select OCR Region"
                else:
                    roblox_rect = get_window_rect(fg.hwnd) if roblox_active else None
                    mon = cfg.region.to_mss_dict(roblox_rect)

                    try:
                        raw_grab = sct.grab(mon)
                        frame_bgra = np.asarray(raw_grab)
                        frame_bgr = frame_bgra[:, :, :3]
                        health_grabs += 1
                    except Exception as exc:
                        status_str = f"Capture error: {exc}"
                        frame_bgr = None
                        self._log_error(
                            "capture_error",
                            f"Screen grab failed: {exc}",
                            data={"mon": mon, "roblox_rect": roblox_rect},
                        )
                        # Recreate mss capture handle on error
                        try:
                            sct.close()
                        except Exception:
                            pass
                        sct = mss.mss()
                        health_resets += 1

                    if frame_bgr is not None and frame_bgr.size > 0:
                        gray_small = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
                        frame_max = int(gray_small.max())

                        # Detect stale/black capture frames (e.g. DWM/fullscreen reset)
                        if frame_max < 5:
                            consecutive_black += 1
                            if consecutive_black in (1, 10) or consecutive_black % 30 == 0:
                                self._log_warn(
                                    "black_frame",
                                    f"Captured frame is nearly black (max_luma={frame_max}, streak={consecutive_black})",
                                    data={"mon": mon, "roblox_rect": roblox_rect, "max_luma": frame_max},
                                )
                            if consecutive_black == 10 or (consecutive_black > 10 and consecutive_black % 30 == 0):
                                try:
                                    sct.close()
                                except Exception:
                                    pass
                                sct = mss.mss()
                                last_ocr_gray = None
                                health_resets += 1
                                self._log_info("mss_reset", "Recreated mss capture context after black frames")
                        else:
                            consecutive_black = 0

                        # ROI-size-independent frame-diff against the LAST OCR'd frame.
                        # Never overwrites last_ocr_gray on skipped frames, plus 1.0s heartbeat
                        # (0.4s retry when previous frame missed) so OCR can never get stuck.
                        changed = True
                        changed_px = -1
                        if last_ocr_gray is not None and last_ocr_gray.shape == gray_small.shape:
                            changed_px = int(np.count_nonzero(cv2.absdiff(gray_small, last_ocr_gray) > 16))
                            if changed_px < 6:
                                retry_interval = 0.4 if (not last_ocr_ok) else 1.0
                                changed = (now - last_ocr_t) >= retry_interval

                        if changed:
                            primary_mode = cfg.preprocess_mode
                            alt_mode = "soft_inv" if primary_mode == "raw" else "raw"
                            used_fallback = False
                            fallback_raw_text = ""

                            try:
                                res = ocr.recognize(
                                    frame_bgr,
                                    scale=cfg.preprocess_scale,
                                    mode=primary_mode,
                                )
                                consecutive_errors = 0
                            except Exception as exc:
                                consecutive_errors += 1
                                self._log_error(
                                    "ocr_exception",
                                    f"OCR recognize failed ({consecutive_errors}): {exc}",
                                    data={"traceback": traceback.format_exc(), "engine": ocr.engine_name},
                                )
                                status_str = f"OCR error: {exc}"
                                last_note = f"OCR error: {exc}"
                                last_ocr_t = now
                                last_ocr_ok = False
                                try:
                                    ocr.reset()
                                    health_resets += 1
                                    self._log_info("ocr_reset", f"Re-initialized OCR backend ({ocr.engine_name}) after error")
                                except Exception as rexc:
                                    self._log_error("ocr_reset_failed", f"OCR reset failed: {rexc}")
                                res = None

                            if res is not None:
                                last_ocr_t = now
                                last_latency_ms = res.latency_ms
                                last_raw_text = res.text.strip().replace("\n", " | ")
                                ocr_timestamps.append(now)
                                health_ocr_runs += 1
                                health_lat_sum += res.latency_ms

                                parsed = parse_roblox_coords(res.text)

                                # Automatic preprocess fallback: if primary mode missed, try alternate mode
                                if parsed is None:
                                    try:
                                        res_fb = ocr.recognize(
                                            frame_bgr,
                                            scale=cfg.preprocess_scale,
                                            mode=alt_mode,
                                        )
                                        fallback_raw_text = res_fb.text.strip().replace("\n", " | ")
                                        parsed_fb = parse_roblox_coords(res_fb.text)
                                        if parsed_fb is not None:
                                            parsed = parsed_fb
                                            res = res_fb
                                            last_latency_ms = res_fb.latency_ms
                                            last_raw_text = fallback_raw_text
                                            used_fallback = True
                                            health_fallbacks += 1
                                    except Exception:
                                        pass

                                if parsed is not None:
                                    accepted, rx, ry, rz, reason = self._spike_filter.accept(
                                        parsed.x, parsed.y, parsed.z, timestamp=now
                                    )
                                    if accepted:
                                        was_missing = consecutive_misses >= 3
                                        prev_miss_count = consecutive_misses
                                        consecutive_misses = 0
                                        last_ocr_gray = gray_small
                                        last_ocr_ok = True
                                        health_accepted += 1

                                        is_tp = reason == "teleport_confirmed"
                                        tag = ""
                                        if reason.startswith("ok_repaired"):
                                            tag = " [fix]"
                                        if used_fallback:
                                            tag += f" [{alt_mode}]"
                                        last_note = f"OK{tag} ({rx:.2f}, {ry:.2f}, {rz:.2f})"

                                        if was_missing:
                                            self._log_info(
                                                "ocr_recovered",
                                                f"OCR recovered after {prev_miss_count} misses -> ({rx:.2f}, {ry:.2f}, {rz:.2f}) via {alt_mode if used_fallback else primary_mode}",
                                                data={"prev_misses": prev_miss_count, "coord": [rx, ry, rz], "mode": alt_mode if used_fallback else primary_mode, "raw": last_raw_text},
                                            )
                                        elif used_fallback and (now - last_fallback_log_t >= 10.0):
                                            last_fallback_log_t = now
                                            self._log_info(
                                                "fallback_used",
                                                f"Fallback preprocess ({alt_mode}) parsed coords when {primary_mode} missed: ({rx:.2f}, {ry:.2f}, {rz:.2f})",
                                                data={"primary_mode": primary_mode, "fallback_mode": alt_mode, "coord": [rx, ry, rz], "raw": last_raw_text},
                                            )
                                        if is_tp:
                                            self._log_info(
                                                "teleport_confirmed",
                                                f"Teleport confirmed -> ({rx:.2f}, {ry:.2f}, {rz:.2f})",
                                                data={"coord": [rx, ry, rz], "raw": last_raw_text},
                                            )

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
                                        health_spikes += 1
                                        last_ocr_ok = False
                                        # Don't freeze reference on pending teleport confirmation so
                                        # subsequent confirmation frames run immediately even if stationary.
                                        if not reason.startswith("spike_pending"):
                                            last_ocr_gray = gray_small
                                        last_note = f"Filtered {reason}"
                                        status_str = "Tracking (Spike filtered)"
                                        self._log_warn(
                                            "spike_filtered",
                                            f"Filtered coord ({parsed.x:.2f}, {parsed.y:.2f}, {parsed.z:.2f}) | {reason}",
                                            data={"coord": [parsed.x, parsed.y, parsed.z], "reason": reason, "raw": last_raw_text},
                                        )
                                else:
                                    consecutive_misses += 1
                                    health_misses += 1
                                    last_ocr_gray = gray_small
                                    last_ocr_ok = False
                                    last_note = "No (x, y, z) matched"
                                    status_str = "Scanning — no coords found"

                                    if consecutive_misses <= 5 or consecutive_misses % 15 == 0:
                                        f_mean = round(float(gray_small.mean()), 1)
                                        f_min = int(gray_small.min())
                                        f_std = round(float(gray_small.std()), 1)
                                        self._log_warn(
                                            "ocr_miss",
                                            (
                                                f"OCR miss #{consecutive_misses} | mode={primary_mode} raw={last_raw_text!r} | "
                                                f"fb({alt_mode})={fallback_raw_text!r} | "
                                                f"luma mean={f_mean} min={f_min} max={frame_max} std={f_std}"
                                            ),
                                            data={
                                                "streak": consecutive_misses,
                                                "primary_mode": primary_mode,
                                                "raw_text": last_raw_text,
                                                "fallback_mode": alt_mode,
                                                "fallback_raw_text": fallback_raw_text,
                                                "frame_mean": f_mean,
                                                "frame_min": f_min,
                                                "frame_max": frame_max,
                                                "frame_std": f_std,
                                                "changed_px": changed_px,
                                                "latency_ms": round(res.latency_ms, 2),
                                                "mon": mon,
                                                "roblox_rect": roblox_rect,
                                            },
                                        )

                                    # Self-recovery: if OCR misses 20 times in a row (and every 30 after),
                                    # recreate both mss capture context and WinRT OCR engine.
                                    if consecutive_misses == 20 or (consecutive_misses > 20 and consecutive_misses % 30 == 0):
                                        self._log_warn(
                                            "auto_recovery",
                                            f"Sustained OCR misses ({consecutive_misses}) — recreating capture context & OCR engine",
                                            data={"streak": consecutive_misses, "mon": mon, "roblox_rect": roblox_rect},
                                        )
                                        try:
                                            sct.close()
                                        except Exception:
                                            pass
                                        sct = mss.mss()
                                        try:
                                            ocr.reset()
                                        except Exception as rexc:
                                            self._log_error("ocr_reset_failed", f"OCR reset failed during recovery: {rexc}")
                                        last_ocr_gray = None
                                        health_resets += 1
                        else:
                            status_str = "Idle (stationary)"

                        # Emit preview thumbnail at ~4 Hz so UI stays crisp with minimal overhead
                        if now - last_preview_t >= 0.25:
                            last_preview_t = now
                            rgb = np.ascontiguousarray(cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB))
                            h, w = rgb.shape[:2]
                            qimg = QImage(rgb.data, w, h, w * 3, QImage.Format.Format_RGB888).copy()
                            self.preview_updated.emit(qimg, last_raw_text, last_note)

                if status_str != prev_status:
                    # Avoid spamming Idle <-> Tracking flip-flops every second
                    if not ({status_str, prev_status} <= {"Tracking Roblox", "Tracking (Always Read)", "Idle (stationary)"}):
                        self._log_info(
                            "status_change",
                            f"Status: {prev_status or 'Init'} -> {status_str}",
                            data={"from": prev_status, "to": status_str, "fg_process": fg.process_name, "roblox_active": roblox_active},
                        )
                    prev_status = status_str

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

                # Periodic 30-second health summary in logs
                if now - last_health_t >= 30.0:
                    last_health_t = now
                    ram_mb = proc.memory_info().rss / (1024.0 * 1024.0)
                    try:
                        handles = proc.num_handles()
                    except Exception:
                        handles = -1
                    avg_lat = (health_lat_sum / health_ocr_runs) if health_ocr_runs > 0 else 0.0
                    self._log_info(
                        "health",
                        (
                            f"Health (30s): grabs={health_grabs} ocr={health_ocr_runs} ok={health_accepted} "
                            f"misses={health_misses} fb={health_fallbacks} spikes={health_spikes} resets={health_resets} | "
                            f"avg={avg_lat:.1f}ms | RAM={ram_mb:.1f}MB handles={handles} | status={status_str}"
                        ),
                        data={
                            "grabs": health_grabs,
                            "ocr_runs": health_ocr_runs,
                            "accepted": health_accepted,
                            "misses": health_misses,
                            "fallbacks": health_fallbacks,
                            "spikes": health_spikes,
                            "resets": health_resets,
                            "avg_latency_ms": round(avg_lat, 2),
                            "ram_mb": round(ram_mb, 1),
                            "handles": handles,
                            "status": status_str,
                            "fg_process": fg.process_name,
                        },
                    )
                    health_grabs = 0
                    health_ocr_runs = 0
                    health_accepted = 0
                    health_misses = 0
                    health_spikes = 0
                    health_fallbacks = 0
                    health_resets = 0
                    health_lat_sum = 0.0

                # Sleep pacing: gentle when waiting/paused, precise when tracking
                if not should_read:
                    time.sleep(0.10)
                else:
                    target_period = 1.0 / max(1.0, min(60.0, float(cfg.poll_hz)))
                    elapsed = time.perf_counter() - loop_start
                    remaining = target_period - elapsed
                    if remaining > 0.002:
                        time.sleep(remaining)
        except Exception as exc:
            self._log_error(
                "worker_crash",
                f"CaptureWorker crashed unexpectedly: {exc}",
                data={"traceback": traceback.format_exc()},
            )
            raise
        finally:
            try:
                sct.close()
            except Exception:
                pass
            ocr.close()
            self._log_info("worker_stop", "CaptureWorker stopped cleanly")
