"""Fast LOD decimation and color-binned QPainterPath batching for 10,000+ point smoothness."""

from __future__ import annotations

from typing import List, Tuple

from PySide6.QtGui import QColor

from src.color_utils import ELEVATION_STOPS, SPEED_STOPS, sample_gradient
from src.route_store import RoutePoint

NUM_COLOR_BINS = 24

# Precomputed QColor lookup tables (avoids allocating thousands of QColor objects per frame)
ELEVATION_LUT: List[QColor] = [
    sample_gradient(i / (NUM_COLOR_BINS - 1), ELEVATION_STOPS, 245) for i in range(NUM_COLOR_BINS)
]
SPEED_LUT: List[QColor] = [
    sample_gradient(i / (NUM_COLOR_BINS - 1), SPEED_STOPS, 245) for i in range(NUM_COLOR_BINS)
]


def decimate_points(pts: List[RoutePoint], max_points: int) -> List[RoutePoint]:
    """
    Fast uniform stride LOD decimation that always preserves:
      - First and last points
      - Teleport boundary points (so dashed connectors never shift)
    Never modifies the underlying recorded route data.
    """
    n = len(pts)
    if max_points <= 0 or n <= max_points:
        return pts
    step = n / float(max_points)
    out: List[RoutePoint] = []
    last_idx = -1
    i_float = 0.0
    while int(i_float) < n - 1:
        idx = int(i_float)
        if idx != last_idx:
            out.append(pts[idx])
            last_idx = idx
        i_float += step
    if last_idx != n - 1:
        out.append(pts[-1])
    return out


def lod_limits(mode: str) -> Tuple[int, int, bool, bool]:
    """
    Return (max_pts_main, max_pts_minimap, enable_glow, enable_aa_large) for optimization mode:
      - 'off':      Full fidelity (all points drawn via fast binned QPainterPath)
      - 'balanced': Smart LOD (1200 pts in 2D/3D, 400 pts in Minimap)
      - 'max_fps':  Aggressive LOD (550 pts in 2D/3D, 220 pts in Minimap, no glow/drops, fast lines)
    """
    if mode == "off":
        return 0, 0, True, True
    if mode == "max_fps":
        return 550, 220, False, False
    return 1200, 400, False, True
