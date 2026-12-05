<div align="center">

<img src="assets/minimap-icon.png" alt="Roblox Coordinate Trail Minimap Icon" width="180" />

# Roblox Coordinate Trail

**Real-time Studs OCR, 2D/3D Route Mapper & Click-Through Minimap Overlay for Roblox**

[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6?style=flat-square&logo=windows)](https://github.com/BlackwellArchitecture/Roblox-Coordinate-Trail)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![UI](https://img.shields.io/badge/UI-PySide6%20(Qt6)-41CD52?style=flat-square&logo=qt&logoColor=white)](https://doc.qt.io/qtforpython-6/)
[![OCR](https://img.shields.io/badge/OCR-Windows%20Native%20WinRT-00A4EF?style=flat-square)](https://learn.microsoft.com/en-us/uwp/api/windows.media.ocr.ocrengine)
[![Safety](https://img.shields.io/badge/External-Zero%20Memory%20Access-22C55E?style=flat-square)](#qa--faq)

</div>

---

**Roblox Coordinate Trail** (`Roblox Coords Reader`) is a lightweight Windows desktop application that reads Roblox's built-in `Player Replication Focus` stud coordinates `(x, y, z)` using fast local **Windows Native OCR** (`~5 ms`, `~50–100 MB RAM`), plots your movement trail live in **2D & 3D**, and overlays a transparent, click-through **Minimap** right on top of your game.

> **100% External & Anti-Cheat Safe:** Uses only standard screen capture (`mss`), local OCR, and Win32 window/hotkey APIs. **Zero memory reading, zero DLL injection, and zero low-level keyboard hooks.**

---

## Screenshot

<div align="center">
  <img src="assets/screenshot.png" alt="Roblox Coordinate Trail Main Window — Split 2D & 3D View with Live OCR Telemetry" width="100%" />
</div>

*Main desktop interface running in **Split 2D + 3D** mode with elevation color gradients, ghost route comparison, custom waypoints, live OCR region preview, and post-scan timeline replay scrubber.*

---

## Features

### Capture, OCR & Signal Integrity
- **Windows Native WinRT OCR (Primary) + RapidOCR Fallback:** Uses Windows' built-in `Windows.Media.Ocr` engine for ~5 ms recognition at ~50–100 MB RAM, automatically falling back to `RapidOCR (ONNX)` if the Windows English OCR language pack isn't installed.
- **Roblox Focus Gating (`0%` Idle OCR CPU):** Automatically pauses OCR whenever Roblox (`RobloxPlayerBeta.exe`, `RobloxStudioBeta.exe`, or Microsoft Store Roblox) is not the foreground window (toggleable in Settings).
- **Frame-Diff Idle Skipping:** Compares grayscale crops before running OCR—when your character stands still and the coordinate pixels don't change, OCR is skipped completely.
- **Slashed-Zero (`9` → `0`) Auto-Repair:** Roblox's debug monospace font draws `0` with a diagonal slash that OCR engines frequently misread as `9`. The parser automatically detects single/double `9 → 0` digit glitches and repairs them using velocity continuity.
- **Velocity-Aware Spike & Teleport Filter:** Rejects physically impossible OCR outlier spikes based on `max_speed_studs_s * dt`, while still confirming genuine Roblox teleports/respawns once consistent across `N` consecutive frames (breaking the trail cleanly with a dashed connector).
- **DPI-Aware Region Selector:** Full virtual-desktop snipping overlay with instant live OCR verification before confirming, plus optional **Roblox-window relative anchoring** so moving your game window won't break capture.

### Visualization & Analysis
- **2D Top-Down, Interactive 3D & Split View:** Inspect your `(X, Y-up, Z)` stud trail from above or in a hardware-agnostic pure NumPy + `QPainter` 3D perspective viewer with orbit, pan, zoom, camera presets (`Iso`, `Top`, `Front`, `Side`, `Fit`), stud grid, scale bar, and elevation drop-lines.
- **Color Gradients:** Colorize trails by **Elevation (`Y`)**, **Speed (`studs/s`)**, or **Solid** color.
- **High-FPS Rendering Engine:** Uses 24-bin precomputed color LUTs, batched `QPainterPath` rendering, and configurable LOD decimation (`Off`, `Balanced`, `Max FPS`) so routes with **10,000+ points** stay buttery smooth.
- **Post-Scan Timeline Replay Scrubber:** Scrub through any recorded run point-by-point or play it back at variable speed while watching live stats update.
- **Multi-Run Ghost Comparison:** Save and reload routes as **JSON** or **CSV**, and overlay multiple saved runs simultaneously in distinct high-contrast colors to compare lines and splits.
- **Post-Recording Spike Cleaner:** Re-run the slashed-zero repair and velocity spike filter on any recorded or loaded route with one click.

### Tactical Minimap & Waypoints
- **Transparent Click-Through Minimap Overlay:** Always-on-top floating HUD rendered on top of Roblox.
  - **Locked Mode (`WS_EX_TRANSPARENT`):** 100% click-through—mouse clicks pass straight to Roblox.
  - **Unlocked Mode:** Drag anywhere to reposition, drag the bottom-right corner to resize.
  - Supports **Auto-Fit**, **Follow Player**, **Trailing-Window Only** (`last N seconds`), **Ghost Route Overlays**, adjustable opacity/zoom, heading arrow, and live coordinate footer.
- **Temporary & Persistent Waypoints:** Drop waypoints at your current position instantly via `Ctrl + Shift + W` (or enter manual `X, Y, Z` coordinates). Choose between **Temporary** (cleared with route) or **Persistent** (saved to `waypoints.json`) with 8 color presets, displayed across 2D, 3D, and Minimap views.
- **Anti-Cheat-Safe Global Hotkeys:** Registered via Win32 `RegisterHotKey` on the main window HWND—no global low-level keyboard hooks.

---

## Architecture

Roblox Coordinate Trail uses a decoupled **producer-consumer** architecture separating background screen capture/OCR from the Qt6 UI thread so rendering never blocks capture and capture never freezes the interface.

```mermaid
flowchart LR
    subgraph OS["Windows OS / Roblox"]
        RBLX["Roblox Debug HUD<br/>(Player Replication Focus)"]
        WIN32["Win32 API<br/>(Foreground / DPI / RegisterHotKey)"]
    end

    subgraph Worker["Background Thread (src/capture_worker.py)"]
        MSS["mss Screen Grab<br/>(ROI Crop)"]
        DIFF["Grayscale Frame-Diff<br/>(Idle Skipper)"]
        OCR["OcrManager<br/>(WinRT Native / RapidOCR)"]
        PARSE["coord_parser.py<br/>(Regex + Slashed-0 Repair + SpikeFilter)"]
    end

    subgraph Core["State & Persistence"]
        ROUTE["RouteSession<br/>(src/route_store.py)"]
        WP["WaypointStore<br/>(src/waypoint_store.py)"]
        CFG["AppConfig<br/>(src/config.py)"]
    end

    subgraph UI["Qt6 Main Thread (src/main_window.py)"]
        V2D["Route2DView<br/>(2D Top-Down)"]
        V3D["Route3DView<br/>(NumPy 3D Projection)"]
        MM["MinimapOverlay<br/>(Click-Through HUD)"]
        OPT["render_opt.py<br/>(LOD + 24-Bin LUT Paths)"]
    end

    RBLX --> MSS
    WIN32 -->|"Focus Gate & Window Rect"| MSS
    MSS --> DIFF -->|"Pixels Changed"| OCR --> PARSE
    PARSE -->|"Qt Signal: coord_received"| ROUTE
    ROUTE --> OPT
    WP --> V2D & V3D & MM
    OPT --> V2D & V3D & MM
    WIN32 -->|"WM_HOTKEY"| UI
    CFG <--> UI
```

### Module Breakdown

| Module | Responsibility |
| :--- | :--- |
| [`main.py`](main.py) | Enables Per-Monitor V2 DPI awareness and launches the `PySide6` `QApplication` and `MainWindow`. |
| [`src/capture_worker.py`](src/capture_worker.py) | `QThread` loop that gates on Roblox focus, grabs the ROI via `mss`, skips unchanged frames via grayscale `absdiff`, invokes OCR, runs `SpikeFilter`, and emits coordinates, preview frames (~4 Hz), and CPU/RAM/Hz telemetry. |
| [`src/ocr_engine.py`](src/ocr_engine.py) | Preprocesses crops (`raw` dark-padded or `soft_inv` contrast-stretched) and manages `WinRTOcrBackend` (primary) and `RapidOcrBackend` (lazy ONNX fallback). |
| [`src/coord_parser.py`](src/coord_parser.py) | Multi-strategy parser (`Replication Focus` anchor → float-line preference → joined fallback), INT32_MAX sentinel rejection, `repair_slashed_zero_axis()` (`9 → 0` continuity repair), and velocity-aware `SpikeFilter` with multi-frame teleport confirmation. |
| [`src/route_store.py`](src/route_store.py) | `RoutePoint`, `RouteSession`, and `RouteStats` models; distance/speed/elevation gain calculations; post-scan spike cleaning; JSON & CSV import/export. |
| [`src/waypoint_store.py`](src/waypoint_store.py) | Temporary and persistent (`waypoints.json`) waypoint models and JSON serialization. |
| [`src/render_opt.py`](src/render_opt.py) | Stride-based LOD decimation (`decimate_points`) preserving endpoints/teleports and precomputed 24-bin `ELEVATION_LUT` / `SPEED_LUT` tables for batched `QPainterPath` drawing. |
| [`src/window_monitor.py`](src/window_monitor.py) | Pure `ctypes` Win32 helpers for active foreground window/process detection, Roblox window bounding-rect lookup, and Per-Monitor V2 DPI awareness. |
| [`src/hotkeys.py`](src/hotkeys.py) | `QAbstractNativeEventFilter` wrapping Win32 `RegisterHotKey` / `WM_HOTKEY` for hook-free global shortcuts. |
| [`src/main_window.py`](src/main_window.py) | Main dark-themed Qt6 window hosting the toolbar, 5 sidebar tabs (`Live`, `Routes`, `Waypoints`, `Minimap`, `Settings`), view splitter, and timeline replay scrubber. |
| [`src/widgets/route_2d_view.py`](src/widgets/route_2d_view.py) | Interactive 2D X/Z stud map with pan, scroll-zoom, adaptive grid, scale bar, hover tooltips, and waypoint/ghost rendering. |
| [`src/widgets/route_3d_view.py`](src/widgets/route_3d_view.py) | Hardware-agnostic 3D perspective renderer using vectorized NumPy camera projection, orbit/pan/zoom, presets, elevation drop-lines, and XYZ axis gizmo. |
| [`src/widgets/minimap_overlay.py`](src/widgets/minimap_overlay.py) | Frameless, translucent, always-on-top HUD widget with Win32 `WS_EX_TRANSPARENT` click-through toggling and drag/resize handles when unlocked. |
| [`src/widgets/region_selector.py`](src/widgets/region_selector.py) | Full-virtual-desktop snipping overlay with live OCR test readout and Roblox-window relative anchoring. |

---

## Setup & Usage Tutorial

### Prerequisites
- **OS:** Windows 10 or Windows 11 (required for WinRT Native OCR and Win32 click-through overlay APIs)
- **Python:** Python 3.10 or newer

### 1. Installation

Clone the repository and install dependencies into a virtual environment:

```powershell
git clone https://github.com/BlackwellArchitecture/Roblox-Coordinate-Trail.git
cd Roblox-Coordinate-Trail

python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
```

### 2. Launch the Application

Double-click **`run.bat`** (launches without a console window via `pythonw.exe`), or run from PowerShell:

```powershell
.\.venv\Scripts\python.exe main.py
```

### 3. Enable Roblox's Coordinate Display

1. Join any Roblox experience.
2. Press **`Ctrl + Shift + F3`** (or **`Shift + F3`** depending on your keyboard/Roblox version) to open the **Streaming / Network** debug overlay.
3. Locate the **`Player Replication Focus:`** section showing `(x: ..., y: ..., z: ...)` in studs.

### 4. Select the OCR Capture Region

1. In Roblox Coordinate Trail, click **`Select OCR Region`** in the top toolbar.
2. Drag a **tight box** around the `(x: ..., y: ..., z: ...)` coordinate line under `Player Replication Focus:` (you can also include the `Player Replication Focus:` label—the parser automatically ignores `Player Region` and `Last Known Server Stream Center`).
3. Verify the instant OCR test banner at the top of the selector turns green and displays your parsed `(x, y, z)` coordinates.
4. *(Optional)* Check **`Anchor relative to Roblox window`** if you play in windowed mode and move the Roblox window around.
5. Press **`Enter`** or click **`Confirm Region`**.

### 5. Track, Map & Compare

- **Focus Roblox and move around:** The top-right status badge switches to **`Tracking Roblox`**, live coordinates update in the **Live** tab, and your trail draws in real time across the **2D Map**, **3D View**, and **Minimap Overlay**.
- **Position your Minimap:** Press **`Ctrl + Shift + L`** to unlock the minimap, drag it to your preferred corner of the screen, resize it from the bottom-right corner, and press **`Ctrl + Shift + L`** again to lock it back into click-through mode.
- **Drop Waypoints:** Press **`Ctrl + Shift + W`** while playing to mark landmarks (checkpoints, spawns, loot spots) immediately on the 2D, 3D, and Minimap views.
- **Save & Compare Runs:** Open the **Routes** tab to save your run as **JSON** or **CSV**, load past runs as **Overlaid Ghost Routes**, or click **Clean Spikes** to post-process an existing trail.

---

## Global Hotkeys

All hotkeys work globally while Roblox is focused (via Win32 `RegisterHotKey`):

| Hotkey | Action |
| :--- | :--- |
| **`Ctrl + Shift + M`** | Toggle the **Minimap** overlay on / off |
| **`Ctrl + Shift + L`** | **Lock / Unlock** the Minimap (`Locked` = click-through to Roblox; `Unlocked` = drag & resize) |
| **`Ctrl + Shift + R`** | **Start / Pause** live OCR scanning |
| **`Ctrl + Shift + W`** | **Drop a Waypoint** at your current `(x, y, z)` coordinates |

---

## Q&A / FAQ

<details>
<summary><strong>Is this safe to use with Roblox / Hyperion anti-cheat?</strong></summary>

Yes. Roblox Coordinate Trail is **100% external**. It never reads Roblox process memory, never injects DLLs, never modifies game files, and never installs low-level keyboard hooks. It only captures a small rectangle of your screen (just like OBS or ShareX), runs local OCR on that image, and draws a standard transparent Windows overlay.
</details>

<details>
<summary><strong>Why does the app sometimes pause and show "Waiting for Roblox"?</strong></summary>

By default, **Roblox Focus Gating** (`Only scan when Roblox is active`) is enabled so the app uses `0%` OCR CPU when you alt-tab to a browser or another app. As soon as you click back into Roblox, scanning resumes automatically. If you want to test or record while another window is focused (e.g., watching a video or testing on a screenshot), disable **Only scan when Roblox is active** in the **Settings** tab.
</details>

<details>
<summary><strong>Why did OCR misread a <code>0</code> as a <code>9</code> in my coordinates?</strong></summary>

Roblox's debug overlay uses a monospace font with a **slashed zero** (`0` with a diagonal line inside), which OCR engines occasionally confuse with `9` (e.g., `1708.68` → `1798.68`). Make sure **`Repair slashed '0' misread as '9'`** is enabled in **Settings** and keep Preprocess Mode on **`raw`** (default). You can also run **Clean Spikes** in the **Routes** tab on any previously saved route.
</details>

<details>
<summary><strong>What happens when I teleport, respawn, or use a portal in-game?</strong></summary>

Single-frame OCR glitches are rejected by the velocity-aware `SpikeFilter`, whereas genuine teleports/respawns are automatically accepted once the new location remains consistent for **`Spike Confirm Frames`** consecutive readings (default: `3` frames). When a teleport is confirmed, the trail breaks cleanly and draws a subtle dashed connector instead of a solid line across the map.
</details>

<details>
<summary><strong>Does it work on multi-monitor setups and 125% / 150% Windows DPI scaling?</strong></summary>

Yes. `enable_dpi_awareness()` enables **Per-Monitor V2 DPI Awareness** at startup, and the Region Selector captures the full virtual desktop (`sct.monitors[0]`) in physical pixel coordinates so multi-monitor offsets and mixed scaling ratios align accurately.
</details>

<details>
<summary><strong>How much CPU and RAM does it use?</strong></summary>

With the default **Balanced** profile (`12 Hz` target poll rate) and **Windows Native OCR**, typical usage is **~1–3% CPU** while actively moving, **~0% OCR CPU** when standing still (frame-diff skip) or alt-tabbed (focus gating), and **~50–100 MB RAM**. You can switch to **Ultra-Light (`5 Hz`)** or **High-Speed (`25 Hz`)** in **Settings**, and tune rendering LOD (`Off`, `Balanced`, `Max FPS`) for very long sessions.
</details>

<details>
<summary><strong>What if Windows Native OCR isn't available on my system?</strong></summary>

When **OCR Engine** is set to `auto` (default), the app automatically falls back to **RapidOCR (ONNX)** if the Windows `en-US` / user-profile OCR language pack is missing. You can also install the Windows English language pack in Windows Settings → *Time & Language* → *Language & region* for the fastest ~5 ms native performance.
</details>

<details>
<summary><strong>Does it support Roblox Studio and the Microsoft Store version of Roblox?</strong></summary>

Yes. `src/window_monitor.py` recognizes `RobloxPlayerBeta.exe`, `RobloxPlayerLauncher.exe`, `RobloxStudioBeta.exe`, and the UWP/Microsoft Store Roblox window (`ApplicationFrameHost.exe` with title `Roblox`).
</details>

<details>
<summary><strong>Where are my settings, routes, and waypoints stored?</strong></summary>

- **Settings:** `config.json` in the project root (created automatically on first launch).
- **Persistent Waypoints:** `waypoints.json` in the project root.
- **Saved Routes:** `./routes/` directory as `.json` (full metadata + points) or `.csv` (`t_sec, x_studs, y_studs, z_studs, speed_studs_s, is_teleport`) for easy import into Excel, Python, or Blender.
</details>
