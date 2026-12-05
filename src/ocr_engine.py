"""Fast, low-RAM OCR backends optimized for Roblox's Streaming coordinate HUD."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Optional

import cv2
import numpy as np


@dataclass
class OcrResult:
    text: str
    latency_ms: float
    engine_name: str


def preprocess_crop(bgr: np.ndarray, scale: float = 2.0, mode: str = "soft_inv") -> np.ndarray:
    """
    Prepare a captured BGR crop for OCR while preserving monospace anti-aliasing.

    Returns a contiguous BGRA uint8 image ready for WinRT SoftwareBitmap (or BGR for RapidOCR).
    """
    if bgr is None or bgr.size == 0:
        return np.zeros((16, 16, 4), dtype=np.uint8)

    img = bgr
    if img.ndim == 3 and img.shape[2] == 4:
        img = cv2.cvtColor(img, cv2.COLOR_BGRA2BGR)

    scale = max(1.0, min(4.0, float(scale)))
    if abs(scale - 1.0) > 0.05:
        img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)

    if mode == "soft_inv":
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        # Soft contrast stretch preserves anti-aliased thin characters ('.', ':', '-')
        stretched = np.clip((gray.astype(np.float32) - 40.0) * (255.0 / 180.0), 0.0, 255.0).astype(np.uint8)
        inv = 255 - stretched
        padded = cv2.copyMakeBorder(inv, 12, 12, 12, 12, cv2.BORDER_CONSTANT, value=255)
        return np.ascontiguousarray(cv2.cvtColor(padded, cv2.COLOR_GRAY2BGRA))

    # "raw" mode: dark padding matching Roblox's translucent black panel
    padded = cv2.copyMakeBorder(img, 12, 12, 12, 12, cv2.BORDER_CONSTANT, value=(15, 15, 15))
    return np.ascontiguousarray(cv2.cvtColor(padded, cv2.COLOR_BGR2BGRA))


class WinRTOcrBackend:
    """Windows native WinRT OcrEngine (~5 ms latency, ~30-50 MB RAM)."""

    name = "Windows Native OCR"

    def __init__(self) -> None:
        from winrt.windows.globalization import Language
        from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.media.ocr import OcrEngine
        from winrt.windows.storage.streams import DataWriter

        self._BitmapAlphaMode = BitmapAlphaMode
        self._BitmapPixelFormat = BitmapPixelFormat
        self._SoftwareBitmap = SoftwareBitmap
        self._DataWriter = DataWriter

        engine = OcrEngine.try_create_from_language(Language("en-US"))
        if engine is None:
            engine = OcrEngine.try_create_from_user_profile_languages()
        if engine is None:
            raise RuntimeError("Windows OCR language pack is unavailable on this machine.")
        self._engine = engine
        self._loop = asyncio.new_event_loop()

    async def _recognize_async(self, bgra: np.ndarray) -> str:
        h, w = bgra.shape[:2]
        writer = self._DataWriter()
        writer.write_bytes(bgra.tobytes())
        buf = writer.detach_buffer()
        sb = self._SoftwareBitmap.create_copy_from_buffer(
            buf,
            self._BitmapPixelFormat.BGRA8,
            w,
            h,
            self._BitmapAlphaMode.IGNORE,
        )
        res = await self._engine.recognize_async(sb)
        return "\n".join(line.text for line in res.lines)

    def recognize(self, bgr: np.ndarray, scale: float = 2.0, mode: str = "soft_inv") -> OcrResult:
        t0 = time.perf_counter()
        bgra = preprocess_crop(bgr, scale=scale, mode=mode)
        text = self._loop.run_until_complete(self._recognize_async(bgra))
        dt = (time.perf_counter() - t0) * 1000.0
        return OcrResult(text=text, latency_ms=dt, engine_name=self.name)

    def close(self) -> None:
        try:
            self._loop.close()
        except Exception:
            pass


class RapidOcrBackend:
    """Fallback ONNX OCR backend (lazy-loaded only if explicitly selected or WinRT unavailable)."""

    name = "RapidOCR (ONNX)"

    def __init__(self) -> None:
        from rapidocr_onnxruntime import RapidOCR

        self._ocr = RapidOCR()

    def recognize(self, bgr: np.ndarray, scale: float = 2.0, mode: str = "soft_inv") -> OcrResult:
        t0 = time.perf_counter()
        img = bgr
        if img.ndim == 3 and img.shape[2] == 4:
            img = cv2.cvtColor(img, cv2.COLOR_BGRA2BGR)
        h, w = img.shape[:2]
        # Single-line tight crop -> recognition-only mode is ~10x faster
        if h <= 75 and w >= h * 2.5:
            res, _ = self._ocr(img, use_det=False, use_cls=False, use_rec=True)
        else:
            res, _ = self._ocr(img)
        lines = [item[1] for item in res] if res else []
        dt = (time.perf_counter() - t0) * 1000.0
        return OcrResult(text="\n".join(lines), latency_ms=dt, engine_name=self.name)

    def close(self) -> None:
        pass


class OcrManager:
    """Selects and caches the active OCR backend with automatic fallback."""

    def __init__(self, preference: str = "auto") -> None:
        self._preference = preference
        self._backend: Optional[object] = None
        self._init_backend(preference)

    def _init_backend(self, preference: str) -> None:
        if self._backend is not None and hasattr(self._backend, "close"):
            self._backend.close()
        self._backend = None
        self._preference = preference

        if preference == "rapidocr":
            self._backend = RapidOcrBackend()
            return

        # "auto" or "winrt"
        try:
            self._backend = WinRTOcrBackend()
        except Exception:
            if preference == "winrt":
                raise
            self._backend = RapidOcrBackend()

    def set_preference(self, preference: str) -> None:
        if preference != self._preference or self._backend is None:
            self._init_backend(preference)

    @property
    def engine_name(self) -> str:
        return getattr(self._backend, "name", "Unknown")

    def recognize(self, bgr: np.ndarray, scale: float = 2.0, mode: str = "soft_inv") -> OcrResult:
        if self._backend is None:
            self._init_backend(self._preference)
        return self._backend.recognize(bgr, scale=scale, mode=mode)

    def close(self) -> None:
        if self._backend is not None and hasattr(self._backend, "close"):
            self._backend.close()
        self._backend = None
