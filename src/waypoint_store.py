"""Waypoint data model and JSON persistence (Temporary vs Persistent waypoints)."""

from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import List

from src.config import APP_DIR

WAYPOINTS_PATH = APP_DIR / "waypoints.json"

WAYPOINT_COLORS = [
    ("Amber", "#FBBF24"),
    ("Crimson", "#F43F5E"),
    ("Emerald", "#34D399"),
    ("Cyan", "#22D3EE"),
    ("Violet", "#A78BFA"),
    ("Orange", "#FB923C"),
    ("Pink", "#F472B6"),
    ("White", "#F8FAFC"),
]


@dataclass
class Waypoint:
    id: str
    name: str
    x: float
    y: float
    z: float
    color: str = "#FBBF24"
    persistent: bool = False  # False = Temporary (cleared on route clear), True = Stay
    visible: bool = True
    created_at: str = ""

    @classmethod
    def create(
        cls,
        name: str,
        x: float,
        y: float,
        z: float,
        color: str = "#FBBF24",
        persistent: bool = False,
    ) -> "Waypoint":
        return cls(
            id=uuid.uuid4().hex[:10],
            name=name.strip() or "Waypoint",
            x=float(x),
            y=float(y),
            z=float(z),
            color=color,
            persistent=bool(persistent),
            visible=True,
            created_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        )


def load_persistent_waypoints(path: Path = WAYPOINTS_PATH) -> List[Waypoint]:
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        out: List[Waypoint] = []
        for item in raw.get("waypoints", []):
            valid = {k: v for k, v in item.items() if k in Waypoint.__dataclass_fields__}
            wp = Waypoint(**valid)
            wp.persistent = True
            out.append(wp)
        return out
    except Exception:
        return []


def save_persistent_waypoints(waypoints: List[Waypoint], path: Path = WAYPOINTS_PATH) -> None:
    persisted = [asdict(w) for w in waypoints if w.persistent]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": 1, "waypoints": persisted}, indent=2), encoding="utf-8")
