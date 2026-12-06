"""Persistent application configuration for Roblox Coords Reader."""

from __future__ import annotations

import json
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, Optional

if getattr(sys, "frozen", False):
    APP_DIR = Path(sys.executable).resolve().parent
    RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
else:
    APP_DIR = Path(__file__).resolve().parent.parent
    RESOURCE_DIR = APP_DIR

CONFIG_PATH = APP_DIR / "config.json"
ROUTES_DIR = APP_DIR / "routes"


@dataclass
class RegionRect:
    """Screen capture region in physical pixels (or relative to Roblox window)."""

    left: int = 2070
    top: int = 1045
    width: int = 440
    height: int = 120
    relative_to_roblox: bool = False

    def is_valid(self) -> bool:
        return self.width >= 10 and self.height >= 10

    def to_mss_dict(self, roblox_rect: Optional[tuple[int, int, int, int]] = None) -> Dict[str, int]:
        if self.relative_to_roblox and roblox_rect is not None:
            rx, ry, _, _ = roblox_rect
            return {
                "left": int(rx + self.left),
                "top": int(ry + self.top),
                "width": int(self.width),
                "height": int(self.height),
            }
        return {
            "left": int(self.left),
            "top": int(self.top),
            "width": int(self.width),
            "height": int(self.height),
        }


@dataclass
class MinimapConfig:
    enabled: bool = True
    locked: bool = True  # True = click-through overlay
    only_when_roblox_active: bool = True
    x: int = 36
    y: int = 80
    width: int = 280
    height: int = 280
    opacity: float = 0.88
    zoom: float = 1.0  # pixels per stud when auto_fit is False
    auto_fit: bool = True
    follow_player: bool = True
    color_mode: str = "elevation"  # "elevation", "speed", "solid"
    show_grid: bool = True
    show_coords: bool = True
    show_trail_only: bool = False
    trail_seconds: float = 60.0


@dataclass
class AppConfig:
    region: RegionRect = field(default_factory=RegionRect)
    minimap: MinimapConfig = field(default_factory=MinimapConfig)

    # OCR & capture settings
    poll_hz: float = 12.0  # Balanced default: 10-15 Hz
    performance_profile: str = "balanced"  # "ultra_light", "balanced", "high_speed", "custom"
    ocr_engine: str = "auto"  # "auto" (WinRT preferred, RapidOCR fallback), "winrt", "rapidocr"
    only_when_roblox_active: bool = True
    preprocess_scale: float = 2.5
    preprocess_mode: str = "raw"  # "raw" (best for Roblox slashed zero) or "soft_inv"

    # Route filtering
    min_move_studs: float = 0.25  # Ignore jitter smaller than this
    max_speed_studs_s: float = 80.0  # Velocity-aware spike rejection limit (studs/sec)
    spike_confirm_frames: int = 3  # Consecutive frames needed to accept a real teleport
    repair_slashed_zero: bool = True  # Auto-fix Roblox slashed '0' misread as '9'

    # Main viewer defaults
    viewer_color_mode: str = "elevation"  # "elevation", "speed", "solid"
    viewer_view_mode: str = "split"  # "2d", "3d", "split"
    render_optimization: str = "balanced"  # "off", "balanced", "max_fps"
    auto_save_routes: bool = True

    def apply_profile(self, profile: str) -> None:
        self.performance_profile = profile
        if profile == "ultra_light":
            self.poll_hz = 5.0
            self.preprocess_scale = 2.0
        elif profile == "balanced":
            self.poll_hz = 12.0
            self.preprocess_scale = 2.5
        elif profile == "high_speed":
            self.poll_hz = 25.0
            self.preprocess_scale = 2.0


def load_config(path: Path = CONFIG_PATH) -> AppConfig:
    ROUTES_DIR.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        cfg = AppConfig()
        save_config(cfg, path)
        return cfg
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        region_raw = raw.pop("region", {})
        minimap_raw = raw.pop("minimap", {})
        region = RegionRect(**{k: v for k, v in region_raw.items() if k in RegionRect.__dataclass_fields__})
        minimap = MinimapConfig(**{k: v for k, v in minimap_raw.items() if k in MinimapConfig.__dataclass_fields__})
        valid_top = {k: v for k, v in raw.items() if k in AppConfig.__dataclass_fields__}
        return AppConfig(region=region, minimap=minimap, **valid_top)
    except Exception:
        return AppConfig()


def save_config(cfg: AppConfig, path: Path = CONFIG_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = asdict(cfg)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
