@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" main.py
    exit /b 0
)
if exist "RobloxCoordsReader.exe" (
    start "" "RobloxCoordsReader.exe"
    exit /b 0
)
py main.py
if errorlevel 1 (
    echo.
    echo Failed to launch Roblox Coords Reader from Python source.
    echo Install dependencies with: pip install -r requirements.txt
    echo Or download the standalone RobloxCoordsReader.exe from GitHub Releases.
    pause
)
