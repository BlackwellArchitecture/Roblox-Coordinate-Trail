"""Dual-format session logger: human-readable (.log) + machine-readable diagnostic (.jsonl)."""

from __future__ import annotations

import json
import os
import platform
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

from src.config import APP_DIR

LOGS_DIR = APP_DIR / "logs"
MAX_SESSION_LOGS = 10


class AppLogger:
    """
    Thread-safe dual logger that writes:
      1) Human-readable log:  logs/session_<ts>.log   (and mirrored to logs/latest.log)
      2) Diagnostic JSONL:    logs/diagnostic_<ts>.jsonl (and mirrored to logs/latest_diagnostic.jsonl)
    """

    def __init__(self, logs_dir: Path = LOGS_DIR) -> None:
        self._lock = threading.Lock()
        self._logs_dir = logs_dir
        self._logs_dir.mkdir(parents=True, exist_ok=True)
        self._prune_old_logs()

        ts = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        self.human_path = self._logs_dir / f"session_{ts}.log"
        self.diag_path = self._logs_dir / f"diagnostic_{ts}.jsonl"
        self.latest_human_path = self._logs_dir / "latest.log"
        self.latest_diag_path = self._logs_dir / "latest_diagnostic.jsonl"

        self._human_f = self.human_path.open("a", encoding="utf-8", buffering=1)
        self._diag_f = self.diag_path.open("a", encoding="utf-8", buffering=1)
        self._latest_human_f = self.latest_human_path.open("w", encoding="utf-8", buffering=1)
        self._latest_diag_f = self.latest_diag_path.open("w", encoding="utf-8", buffering=1)
        self._closed = False
        self._start_mono = time.perf_counter()

    def _prune_old_logs(self) -> None:
        try:
            for pattern in ("session_*.log", "diagnostic_*.jsonl"):
                files = sorted(
                    self._logs_dir.glob(pattern),
                    key=lambda p: p.stat().st_mtime,
                    reverse=True,
                )
                for old in files[MAX_SESSION_LOGS:]:
                    try:
                        old.unlink()
                    except OSError:
                        pass
        except Exception:
            pass

    def _now_str(self) -> str:
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]

    def log(
        self,
        level: str,
        event: str,
        message: str,
        data: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Write one entry to both human-readable and diagnostic JSONL logs."""
        ts_str = self._now_str()
        uptime_s = round(time.perf_counter() - self._start_mono, 3)
        lvl = level.upper().ljust(5)
        human_line = f"[{ts_str}] [{lvl}] {message}\n"

        record: Dict[str, Any] = {
            "ts": ts_str,
            "uptime_s": uptime_s,
            "level": level.upper(),
            "event": event,
            "msg": message,
        }
        if data:
            record["data"] = data
        diag_line = json.dumps(record, ensure_ascii=False, default=str) + "\n"

        with self._lock:
            if self._closed:
                return
            try:
                self._human_f.write(human_line)
                self._latest_human_f.write(human_line)
                self._diag_f.write(diag_line)
                self._latest_diag_f.write(diag_line)
            except Exception:
                pass

    def info(self, event: str, message: str, data: Optional[Dict[str, Any]] = None) -> None:
        self.log("INFO", event, message, data)

    def warn(self, event: str, message: str, data: Optional[Dict[str, Any]] = None) -> None:
        self.log("WARN", event, message, data)

    def error(self, event: str, message: str, data: Optional[Dict[str, Any]] = None) -> None:
        self.log("ERROR", event, message, data)

    def log_session_header(self, config_dict: Dict[str, Any], screen_size: tuple[int, int]) -> None:
        self.info(
            "session_start",
            (
                f"Session started | frozen={getattr(sys, 'frozen', False)} | "
                f"screen={screen_size[0]}x{screen_size[1]} | "
                f"region=({config_dict.get('region', {}).get('left')}, "
                f"{config_dict.get('region', {}).get('top')}) "
                f"{config_dict.get('region', {}).get('width')}x{config_dict.get('region', {}).get('height')} | "
                f"poll={config_dict.get('poll_hz')}Hz | "
                f"mode={config_dict.get('preprocess_mode')} scale={config_dict.get('preprocess_scale')}"
            ),
            data={
                "os": platform.platform(),
                "python": sys.version.split()[0],
                "frozen": getattr(sys, "frozen", False),
                "pid": os.getpid(),
                "screen": {"width": screen_size[0], "height": screen_size[1]},
                "config": config_dict,
            },
        )

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            for f in (self._human_f, self._diag_f, self._latest_human_f, self._latest_diag_f):
                try:
                    f.flush()
                    f.close()
                except Exception:
                    pass
