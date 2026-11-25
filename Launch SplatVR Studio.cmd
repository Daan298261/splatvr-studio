@echo off
if not exist "%~dp0.venv\Scripts\pythonw.exe" (
    echo Set up the SplatVR local environment using README.md before launching.
    pause
    exit /b 1
)
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0scripts\desktop.py" %*
