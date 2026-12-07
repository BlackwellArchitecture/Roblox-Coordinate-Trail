"""Route recording model, statistics calculation, and JSON/CSV persistence."""

from __future__ import annotations

import csv
import json
import math
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


@dataclass
class RoutePoint:
    t: float  # Seconds since route start
    x: float  # Studs (horizontal)
    y: float  # Studs (elevation / vertical)
    z: float  # Studs (horizontal)
    speed: float = 0.0  # Instantaneous 3D speed in studs/sec
    is_teleport: bool = False  # True if jump confirmed (breaks line segment)


@dataclass
class RouteStats:
    point_count: int = 0
    duration_sec: float = 0.0
    distance_2d: float = 0.0
    distance_3d: float = 0.0
    current_speed: float = 0.0
    avg_speed: float = 0.0
    max_speed: float = 0.0
    min_y: float = 0.0
    max_y: float = 0.0
    elevation_gain: float = 0.0
    bounds: Tuple[float, float, float, float, float, float] = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)


# Distinct colors for multi-route comparison overlays
COMPARISON_PALETTE = [
    "#00E5FF",  # Cyan
    "#FF6D00",  # Orange
    "#76FF03",  # Lime
    "#E040FB",  # Magenta
    "#FFD740",  # Amber
    "#FF5252",  # Coral Red
    "#40C4FF",  # Sky Blue
    "#69F0AE",  # Mint
]


@dataclass
class RouteSession:
    name: str = ""
    created_at: str = ""
    notes: str = ""
    color: str = "#00E5FF"
    visible: bool = True
    points: List[RoutePoint] = field(default_factory=list)
    file_path: Optional[str] = None

    _start_wall_time: Optional[float] = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not self.created_at:
            self.created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        if not self.name:
            self.name = f"Route {datetime.now().strftime('%Y-%m-%d %H-%M-%S')}"

    def clear(self) -> None:
        self.points.clear()
        self._start_wall_time = None
        self.created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.name = f"Route {datetime.now().strftime('%Y-%m-%d %H-%M-%S')}"
        self.file_path = None

    def add_sample(
        self,
        x: float,
        y: float,
        z: float,
        *,
        min_move_studs: float = 0.25,
        is_teleport: bool = False,
        wall_time: Optional[float] = None,
    ) -> Optional[RoutePoint]:
        now = time.perf_counter() if wall_time is None else wall_time
        if self._start_wall_time is None:
            self._start_wall_time = now
            pt = RoutePoint(t=0.0, x=x, y=y, z=z, speed=0.0, is_teleport=False)
            self.points.append(pt)
            return pt

        prev = self.points[-1]
        dx = x - prev.x
        dy = y - prev.y
        dz = z - prev.z
        dist3d = math.sqrt(dx * dx + dy * dy + dz * dz)

        if not is_teleport and dist3d < min_move_studs:
            return None

        t_rel = max(prev.t, now - self._start_wall_time)
        dt = max(0.04, t_rel - prev.t)
        speed = 0.0 if is_teleport else (dist3d / dt)
        pt = RoutePoint(t=t_rel, x=x, y=y, z=z, speed=speed, is_teleport=is_teleport)
        self.points.append(pt)
        return pt

    def clean_spikes(
        self,
        max_speed_studs_s: float = 80.0,
        confirm_frames: int = 3,
        repair_slashed_zero: bool = True,
    ) -> Tuple[int, int]:
        """
        Post-process an existing route to repair slashed-zero ('9'->'0') OCR misreads
        and remove impossible velocity spikes. Returns (repaired_count, removed_count).
        """
        from src.coord_parser import SpikeFilter

        if len(self.points) < 2:
            return 0, 0

        sf = SpikeFilter(
            max_speed_studs_s=max_speed_studs_s,
            confirm_frames=confirm_frames,
            repair_slashed_zero=repair_slashed_zero,
        )
        cleaned: List[RoutePoint] = []
        repaired = 0
        removed = 0

        for p in self.points:
            ok, rx, ry, rz, reason = sf.accept(p.x, p.y, p.z, timestamp=p.t)
            if not ok:
                removed += 1
                continue
            if reason.startswith("ok_repaired"):
                repaired += 1
            is_tp = p.is_teleport or (reason == "teleport_confirmed")
            if not cleaned:
                cleaned.append(RoutePoint(t=p.t, x=rx, y=ry, z=rz, speed=0.0, is_teleport=False))
            else:
                prev = cleaned[-1]
                dt = max(0.04, p.t - prev.t)
                d3 = math.sqrt((rx - prev.x) ** 2 + (ry - prev.y) ** 2 + (rz - prev.z) ** 2)
                spd = 0.0 if is_tp else (d3 / dt)
                cleaned.append(RoutePoint(t=p.t, x=rx, y=ry, z=rz, speed=spd, is_teleport=is_tp))

        self.points = cleaned
        return repaired, removed

    def compute_stats(self, up_to_index: Optional[int] = None) -> RouteStats:
        pts = self.points if up_to_index is None else self.points[: max(0, up_to_index + 1)]
        if not pts:
            return RouteStats()

        xs = [p.x for p in pts]
        ys = [p.y for p in pts]
        zs = [p.z for p in pts]

        dist2d = 0.0
        dist3d = 0.0
        elev_gain = 0.0
        max_spd = 0.0

        for i in range(1, len(pts)):
            a, b = pts[i - 1], pts[i]
            if b.is_teleport:
                continue
            dx = b.x - a.x
            dy = b.y - a.y
            dz = b.z - a.z
            dist2d += math.hypot(dx, dz)
            dist3d += math.sqrt(dx * dx + dy * dy + dz * dz)
            if dy > 0:
                elev_gain += dy
            if b.speed > max_spd:
                max_spd = b.speed

        duration = pts[-1].t - pts[0].t
        avg_spd = (dist3d / duration) if duration > 1e-4 else 0.0

        return RouteStats(
            point_count=len(pts),
            duration_sec=duration,
            distance_2d=dist2d,
            distance_3d=dist3d,
            current_speed=pts[-1].speed,
            avg_speed=avg_spd,
            max_speed=max_spd,
            min_y=min(ys),
            max_y=max(ys),
            elevation_gain=elev_gain,
            bounds=(min(xs), max(xs), min(ys), max(ys), min(zs), max(zs)),
        )

    def to_dict(self) -> Dict[str, Any]:
        stats = self.compute_stats()
        return {
            "version": 1,
            "name": self.name,
            "created_at": self.created_at,
            "notes": self.notes,
            "color": self.color,
            "summary": {
                "points": stats.point_count,
                "duration_sec": round(stats.duration_sec, 3),
                "distance_2d_studs": round(stats.distance_2d, 2),
                "distance_3d_studs": round(stats.distance_3d, 2),
                "max_speed_studs_s": round(stats.max_speed, 2),
            },
            "points": [
                {
                    "t": round(p.t, 4),
                    "x": round(p.x, 3),
                    "y": round(p.y, 3),
                    "z": round(p.z, 3),
                    "speed": round(p.speed, 3),
                    "tp": p.is_teleport,
                }
                for p in self.points
            ],
        }

    def save_json(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), indent=2), encoding="utf-8")
        self.file_path = str(path)
        return path

    def save_csv(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["t_sec", "x_studs", "y_studs", "z_studs", "speed_studs_s", "is_teleport"])
            for p in self.points:
                writer.writerow([
                    f"{p.t:.4f}",
                    f"{p.x:.3f}",
                    f"{p.y:.3f}",
                    f"{p.z:.3f}",
                    f"{p.speed:.3f}",
                    "1" if p.is_teleport else "0",
                ])
        return path

    @classmethod
    def load_file(cls, path: Path, color: str = "#00E5FF") -> "RouteSession":
        suffix = path.suffix.lower()
        if suffix == ".csv":
            return cls._load_csv(path, color=color)
        return cls._load_json(path, color=color)

    @classmethod
    def _load_json(cls, path: Path, color: str = "#00E5FF") -> "RouteSession":
        raw = json.loads(path.read_text(encoding="utf-8"))
        pts = [
            RoutePoint(
                t=float(item.get("t", 0.0)),
                x=float(item["x"]),
                y=float(item["y"]),
                z=float(item["z"]),
                speed=float(item.get("speed", 0.0)),
                is_teleport=bool(item.get("tp", False)),
            )
            for item in raw.get("points", [])
        ]
        return cls(
            name=raw.get("name", path.stem),
            created_at=raw.get("created_at", ""),
            notes=raw.get("notes", ""),
            color=raw.get("color", color),
            points=pts,
            file_path=str(path),
        )

    @classmethod
    def _load_csv(cls, path: Path, color: str = "#00E5FF") -> "RouteSession":
        pts: List[RoutePoint] = []
        with path.open("r", newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                t = float(row.get("t_sec", row.get("t", 0.0)))
                x = float(row.get("x_studs", row.get("x", 0.0)))
                y = float(row.get("y_studs", row.get("y", 0.0)))
                z = float(row.get("z_studs", row.get("z", 0.0)))
                spd = float(row.get("speed_studs_s", row.get("speed", 0.0)))
                tp = str(row.get("is_teleport", row.get("tp", "0"))).strip().lower() in ("1", "true", "yes")
                pts.append(RoutePoint(t=t, x=x, y=y, z=z, speed=spd, is_teleport=tp))
        return cls(
            name=path.stem,
            created_at=datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
            color=color,
            points=pts,
            file_path=str(path),
        )
