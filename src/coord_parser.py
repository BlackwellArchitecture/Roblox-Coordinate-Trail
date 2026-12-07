"""Robust parser and glitch-spike filter for Roblox Streaming coordinates."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Optional, Tuple

# Matches (x: 37.51, y: 645.43, z: -84.60) with tolerance for OCR spacing/punctuation quirks
_NUM = r"[-+]?\s*\d+(?:\.\d+)?"
_COORD_PATTERN = re.compile(
    rf"x\s*[:;=]\s*(?P<x>{_NUM})\s*[,;.]?\s*y\s*[:;=]\s*(?P<y>{_NUM})\s*[,;.]?\s*z\s*[:;=]\s*(?P<z>{_NUM})",
    re.IGNORECASE,
)

# Fallback when OCR drops one comma or merges separators, e.g. "(x:37.51 y:645.43 z:-84.60)"
_LOOSE_COORD_PATTERN = re.compile(
    rf"x\s*[:;=]?\s*(?P<x>[-+]?\d+(?:\.\d+)?)\D+y\s*[:;=]?\s*(?P<y>[-+]?\d+(?:\.\d+)?)\D+z\s*[:;=]?\s*(?P<z>[-+]?\d+(?:\.\d+)?)",
    re.IGNORECASE,
)

# Fallback when WinRT OCR drops the leading "(x:" token on wide negative coordinates,
# e.g. "-1811.61, y: 689.79, z: -970.81)" or "1814.09, y: 689.69, z: -976.52)"
_DROPPED_X_PATTERN = re.compile(
    rf"(?<!\d)(?P<x>[-+]?\s*\d+\.\d+)\s*[,;.]?\s*y\s*[:;=]?\s*(?P<y>{_NUM})\s*[,;.]?\s*z\s*[:;=]?\s*(?P<z>{_NUM})",
    re.IGNORECASE,
)

# Sentinel value Roblox shows for Last Known Server Stream Center (INT32_MAX)
INT32_MAX_SENTINEL = 2_000_000_000.0


@dataclass(frozen=True)
class ParsedCoord:
    x: float
    y: float
    z: float
    raw_text: str


def _normalize_ocr_text(text: str) -> str:
    """Clean common monospace OCR confusions inside coordinate tokens."""
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    # Unicode dashes / minus signs -> ASCII hyphen
    for ch in ("−", "–", "—", "―"):
        cleaned = cleaned.replace(ch, "-")
    # Fix common misreads right after x:/y:/z: or inside numeric clusters
    # e.g. 'O' -> '0', 'l'/'I' -> '1' when adjacent to digits/signs/dots
    cleaned = re.sub(r"(?<=[:\-\d\.])[oO](?=[\d\.,\)\s]|$)", "0", cleaned)
    cleaned = re.sub(r"(?<=[:\-\s])[oO](?=[\d\.])", "0", cleaned)
    cleaned = re.sub(r"(?<=[:\-\d\.])[lI](?=[\d\.,\)\s]|$)", "1", cleaned)
    # Remove accidental spaces between minus sign and first digit: "- 84.60" -> "-84.60"
    cleaned = re.sub(r"-\s+(\d)", r"-\1", cleaned)
    # Collapse accidental space around decimal point: "37 . 51" -> "37.51"
    cleaned = re.sub(r"(\d)\s*\.\s*(\d)", r"\1.\2", cleaned)
    return cleaned


_REGION_LABEL_RE = re.compile(r"(?:player\s*reg[i1l]on|\breg[i1l]on\s*:)", re.IGNORECASE)
_STREAM_CENTER_LABEL_RE = re.compile(r"(?:last\s*known|stream\s*center)", re.IGNORECASE)


def _extract_from_text(
    text: str,
    min_decimals: int = 0,
) -> Optional[Tuple[float, float, float]]:
    patterns = (_COORD_PATTERN, _LOOSE_COORD_PATTERN, _DROPPED_X_PATTERN) if min_decimals >= 2 else (_COORD_PATTERN, _LOOSE_COORD_PATTERN)
    for pattern in patterns:
        for m in pattern.finditer(text):
            try:
                gx = m.group("x").replace(" ", "")
                gy = m.group("y").replace(" ", "")
                gz = m.group("z").replace(" ", "")
                if min_decimals > 0:
                    dec_count = ("." in gx) + ("." in gy) + ("." in gz)
                    if dec_count < min_decimals:
                        continue
                x = float(gx)
                y = float(gy)
                z = float(gz)
                # Reject Roblox INT32_MAX server stream center sentinel
                if max(abs(x), abs(y), abs(z)) >= INT32_MAX_SENTINEL:
                    continue
                if any(math.isnan(v) or math.isinf(v) for v in (x, y, z)):
                    continue
                return (x, y, z)
            except ValueError:
                continue
    return None


def _extract_player_region(lines: list[str]) -> Tuple[Optional[Tuple[float, float, float]], set[int]]:
    """
    Locate any `Player Region:` block (and `Last Known Server Stream Center:`)
    so its coordinates can be explicitly blacklisted and its lines skipped.
    """
    region_coords: Optional[Tuple[float, float, float]] = None
    excluded_indices: set[int] = set()

    for idx, line in enumerate(lines):
        if _REGION_LABEL_RE.search(line):
            excluded_indices.add(idx)
            # Check same line and up to 2 following lines for the region tuple
            window_end = min(len(lines), idx + 3)
            window = " ".join(lines[idx:window_end])
            after_label = _REGION_LABEL_RE.split(window, maxsplit=1)[-1]
            before_next = _STREAM_CENTER_LABEL_RE.split(after_label, maxsplit=1)[0]
            coords = _extract_from_text(before_next, min_decimals=0)
            if coords is not None:
                region_coords = coords
            # Mark the immediately following line as excluded if it contains a coord tuple
            if idx + 1 < len(lines) and _extract_from_text(lines[idx + 1], min_decimals=0) is not None:
                excluded_indices.add(idx + 1)
        elif _STREAM_CENTER_LABEL_RE.search(line):
            excluded_indices.add(idx)
            if idx + 1 < len(lines) and _extract_from_text(lines[idx + 1], min_decimals=0) is not None:
                excluded_indices.add(idx + 1)

    return region_coords, excluded_indices


def _matches_region(
    coords: Tuple[float, float, float],
    region_coords: Optional[Tuple[float, float, float]],
) -> bool:
    if region_coords is None:
        return False
    return (
        abs(coords[0] - region_coords[0]) < 1e-6
        and abs(coords[1] - region_coords[1]) < 1e-6
        and abs(coords[2] - region_coords[2]) < 1e-6
    )


def parse_roblox_coords(raw_text: str) -> Optional[ParsedCoord]:
    """
    Parse Roblox Player Replication Focus coordinates from OCR text.

    Supports BOTH:
      1) Tight region crop around `(x: 37.51, y: 645.43, z: -84.60)`
      2) Full Streaming panel crop containing `Player Replication Focus:`
         followed by the coordinate line (automatically ignoring
         `Player Region` and `Last Known Server Stream Center`).

    `Player Region` coordinates (which Roblox always prints as 3 integers like
    `(x: 90, y: 18, z: -9)`) are explicitly detected and rejected so they never
    register as player coordinates.
    """
    if not raw_text or not raw_text.strip():
        return None

    normalized = _normalize_ocr_text(raw_text)
    lines = [ln.strip() for ln in normalized.splitlines() if ln.strip()]

    region_coords, excluded_indices = _extract_player_region(lines)

    # Strategy 1: If the Streaming label "Replication Focus" is present,
    # specifically parse the text immediately following it and stop before
    # "Player Region". If this section fails to parse on a noisy frame,
    # return None rather than falling through to Player Region.
    for idx, line in enumerate(lines):
        low = line.lower()
        if ("replication" in low or "repl ication" in low) and "focus" in low:
            candidate_window = " ".join(lines[idx : idx + 3])
            after_focus = re.split(r"focus\s*:?", candidate_window, maxsplit=1, flags=re.IGNORECASE)[-1]
            before_region = _REGION_LABEL_RE.split(after_focus, maxsplit=1)[0]
            coords = _extract_from_text(before_region, min_decimals=2)
            if coords is not None and not _matches_region(coords, region_coords):
                return ParsedCoord(coords[0], coords[1], coords[2], raw_text.strip())
            return None

    # Strategy 2: Scan non-excluded lines, requiring at least 2 decimal values
    # (Replication Focus uses 2 decimal places on all 3 axes, whereas Player
    # Region is always 3 bare integers with zero decimal points).
    for idx, line in enumerate(lines):
        if idx in excluded_indices:
            continue
        coords = _extract_from_text(line, min_decimals=2)
        if coords is not None and not _matches_region(coords, region_coords):
            return ParsedCoord(coords[0], coords[1], coords[2], line)

    # Strategy 3: Whole non-excluded text joined (in case OCR split x/y/z across lines),
    # still strictly requiring decimal coordinates and rejecting Player Region matches.
    remaining_lines = [ln for idx, ln in enumerate(lines) if idx not in excluded_indices]
    if remaining_lines:
        joined = " ".join(remaining_lines)
        coords = _extract_from_text(joined, min_decimals=2)
        if coords is not None and not _matches_region(coords, region_coords):
            return ParsedCoord(coords[0], coords[1], coords[2], joined)

    return None


def repair_sign_axis(val: float, prev: float, max_delta: float) -> Tuple[float, bool]:
    """
    OCR occasionally drops or hallucinates a leading '-' sign (e.g. -1527.78 -> 1527.78).
    If negating `val` restores smooth continuity with `prev`, repair the sign.
    """
    if abs(val - prev) <= max_delta or val == 0.0:
        return val, False
    if abs(-val - prev) <= max_delta:
        return -val, True
    return val, False


def repair_slashed_zero_axis(val: float, prev: float, max_delta: float) -> Tuple[float, bool]:
    """
    Roblox's Streaming debug font renders '0' with a diagonal slash, which OCR
    frequently misreads as '9' (e.g. 1708.68 -> 1798.68, causing ±9 or ±90 stud spikes).

    If `val` jumps farther than `max_delta` from `prev`, check whether replacing one
    or two '9' digits in the integer part with '0' restores smooth continuity.
    """
    if abs(val - prev) <= max_delta:
        return val, False

    s = f"{val:.2f}"
    dot = s.find(".")
    int_part = s[:dot]
    frac_part = s[dot:]

    nine_positions = [i for i, ch in enumerate(int_part) if ch == "9"]
    if not nine_positions:
        return val, False

    best_val: Optional[float] = None
    best_err = max_delta

    # Single '9' -> '0'
    for pos in nine_positions:
        cand_s = int_part[:pos] + "0" + int_part[pos + 1 :] + frac_part
        try:
            cand = float(cand_s)
        except ValueError:
            continue
        err = abs(cand - prev)
        if err < best_err:
            best_err = err
            best_val = cand

    # Two '9's -> '0' (e.g. 1600 -> 1699)
    if best_val is None and len(nine_positions) >= 2:
        for i in range(len(nine_positions)):
            for j in range(i + 1, len(nine_positions)):
                chars = list(int_part)
                chars[nine_positions[i]] = "0"
                chars[nine_positions[j]] = "0"
                try:
                    cand = float("".join(chars) + frac_part)
                except ValueError:
                    continue
                err = abs(cand - prev)
                if err < best_err:
                    best_err = err
                    best_val = cand

    if best_val is not None:
        return best_val, True
    return val, False


class SpikeFilter:
    """
    Velocity-aware OCR spike filter with Roblox slashed-zero ('9' -> '0') auto-repair.

    - Repairs single/double '9' -> '0' digit misreads when doing so restores physical
      continuity with the previous accepted coordinate.
    - Rejects physically impossible jumps based on `max_speed_studs_s * dt`.
    - Still accepts genuine Roblox teleports/respawns once confirmed across
      `confirm_frames` consecutive consistent readings.
    """

    def __init__(
        self,
        max_speed_studs_s: float = 80.0,
        confirm_frames: int = 3,
        repair_slashed_zero: bool = True,
        base_jitter_studs: float = 3.5,
    ) -> None:
        self.max_speed_studs_s = max(5.0, float(max_speed_studs_s))
        self.confirm_frames = max(1, int(confirm_frames))
        self.repair_slashed_zero = bool(repair_slashed_zero)
        self.base_jitter_studs = max(0.5, float(base_jitter_studs))

        self._last_accepted: Optional[Tuple[float, float, float]] = None
        self._last_time: Optional[float] = None
        self._pending_jump: Optional[Tuple[float, float, float]] = None
        self._pending_count: int = 0

    def reset(self) -> None:
        self._last_accepted = None
        self._last_time = None
        self._pending_jump = None
        self._pending_count = 0

    @staticmethod
    def _dist3d(a: Tuple[float, float, float], b: Tuple[float, float, float]) -> float:
        return math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)

    def accept(
        self,
        x: float,
        y: float,
        z: float,
        timestamp: Optional[float] = None,
    ) -> Tuple[bool, float, float, float, str]:
        import time

        now = time.perf_counter() if timestamp is None else float(timestamp)

        if self._last_accepted is None:
            self._last_accepted = (x, y, z)
            self._last_time = now
            self._pending_jump = None
            self._pending_count = 0
            return True, x, y, z, "initial"

        dt = max(0.02, min(5.0, now - (self._last_time or now)))
        allowed_axis = max(self.base_jitter_studs, self.max_speed_studs_s * dt)
        allowed_3d = max(self.base_jitter_studs + 0.5, self.max_speed_studs_s * dt * 1.15)

        rx, ry, rz = x, y, z
        repaired_sign = False
        repaired_zero = False

        rx, sx = repair_sign_axis(rx, self._last_accepted[0], allowed_axis)
        ry, sy = repair_sign_axis(ry, self._last_accepted[1], allowed_axis)
        rz, sz = repair_sign_axis(rz, self._last_accepted[2], allowed_axis)
        repaired_sign = sx or sy or sz

        if self.repair_slashed_zero:
            rx, fx = repair_slashed_zero_axis(rx, self._last_accepted[0], allowed_axis)
            ry, fy = repair_slashed_zero_axis(ry, self._last_accepted[1], allowed_axis)
            rz, fz = repair_slashed_zero_axis(rz, self._last_accepted[2], allowed_axis)
            repaired_zero = fx or fy or fz

        pt = (rx, ry, rz)
        dist = self._dist3d(self._last_accepted, pt)

        if dist <= allowed_3d:
            self._last_accepted = pt
            self._last_time = now
            self._pending_jump = None
            self._pending_count = 0
            if repaired_sign:
                reason = "ok_repaired_sign"
            elif repaired_zero:
                reason = "ok_repaired_0"
            else:
                reason = "ok"
            return True, rx, ry, rz, reason

        # Reject Roblox Streaming Player Region tuples (floor(coord / 64) integer voxel)
        # so they can never confirm as a teleport even if OCR misreads decimals onto them.
        if (
            abs(x - round(x)) < 1e-6
            and abs(y - round(y)) < 1e-6
            and abs(z - round(z)) < 1e-6
        ):
            exp_rx = math.floor(self._last_accepted[0] / 64.0)
            exp_ry = math.floor(self._last_accepted[1] / 64.0)
            exp_rz = math.floor(self._last_accepted[2] / 64.0)
            if (
                abs(x - exp_rx) <= 1.0
                and abs(y - exp_ry) <= 1.0
                and abs(z - exp_rz) <= 1.0
            ):
                return False, x, y, z, "player_region_rejected"

        # Large jump detected: check if consistent with a pending teleport/respawn
        raw_pt = (x, y, z)
        if self._pending_jump is not None and self._dist3d(self._pending_jump, raw_pt) <= max(12.0, allowed_3d * 2.0):
            self._pending_count += 1
            self._pending_jump = raw_pt
            if self._pending_count >= self.confirm_frames:
                self._last_accepted = raw_pt
                self._last_time = now
                self._pending_jump = None
                self._pending_count = 0
                return True, x, y, z, "teleport_confirmed"
            return False, x, y, z, f"spike_pending({self._pending_count}/{self.confirm_frames})"

        # First outlier frame — hold it pending
        self._pending_jump = raw_pt
        self._pending_count = 1
        if self.confirm_frames <= 1:
            self._last_accepted = raw_pt
            self._last_time = now
            self._pending_jump = None
            self._pending_count = 0
            return True, x, y, z, "accepted"
        return False, x, y, z, f"spike_rejected(d={dist:.1f},lim={allowed_3d:.1f})"
