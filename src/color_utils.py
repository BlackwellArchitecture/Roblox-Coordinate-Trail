"""Color gradients for elevation (Y) and speed (studs/s) visualization."""

from __future__ import annotations

from typing import List, Tuple

from PySide6.QtGui import QColor

# Smooth high-contrast gradient stops (t in [0, 1] -> (R, G, B))
ELEVATION_STOPS: List[Tuple[float, Tuple[int, int, int]]] = [
    (0.00, (56, 102, 242)),   # Deep cobalt (low)
    (0.28, (0, 210, 255)),    # Bright cyan
    (0.55, (52, 232, 158)),   # Emerald mint
    (0.80, (255, 204, 51)),   # Solar gold
    (1.00, (255, 78, 80)),    # Coral crimson (high)
]

SPEED_STOPS: List[Tuple[float, Tuple[int, int, int]]] = [
    (0.00, (70, 130, 180)),   # Cool blue (slow / walking)
    (0.30, (0, 229, 255)),    # Cyan (normal ~16 studs/s)
    (0.60, (118, 255, 3)),    # Electric lime (sprinting)
    (0.85, (255, 171, 0)),    # Amber (fast)
    (1.00, (255, 45, 149)),   # Hot magenta (very fast)
]


def sample_gradient(t: float, stops: List[Tuple[float, Tuple[int, int, int]]], alpha: int = 255) -> QColor:
    t = max(0.0, min(1.0, float(t)))
    for i in range(len(stops) - 1):
        t0, c0 = stops[i]
        t1, c1 = stops[i + 1]
        if t <= t1:
            span = max(1e-6, t1 - t0)
            u = (t - t0) / span
            r = int(round(c0[0] + (c1[0] - c0[0]) * u))
            g = int(round(c0[1] + (c1[1] - c0[1]) * u))
            b = int(round(c0[2] + (c1[2] - c0[2]) * u))
            return QColor(r, g, b, alpha)
    _, last = stops[-1]
    return QColor(last[0], last[1], last[2], alpha)


def color_for_value(value: float, vmin: float, vmax: float, mode: str, fallback_hex: str = "#00E5FF", alpha: int = 255) -> QColor:
    if mode == "solid":
        c = QColor(fallback_hex)
        c.setAlpha(alpha)
        return c
    span = vmax - vmin
    t = 0.5 if span < 1e-4 else (value - vmin) / span
    stops = ELEVATION_STOPS if mode == "elevation" else SPEED_STOPS
    return sample_gradient(t, stops, alpha=alpha)
