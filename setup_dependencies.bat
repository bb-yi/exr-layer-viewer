@echo off
setlocal
set "viewer_python=%~dp0.venv\Scripts\python.exe"
set "viewer_setup_exit=1"

if exist "%viewer_python%" goto check_environment

py -3.13 -c "import struct; raise SystemExit(struct.calcsize('P') != 8)" >nul 2>&1
if errorlevel 1 (
    echo Install Python 3.13 x64 with the Python Launcher, then run this setup again.
    echo https://www.python.org/downloads/windows/
    goto finish
)
py -3.13 -m venv "%~dp0.venv"
if errorlevel 1 goto failed

:check_environment
"%viewer_python%" -c "import struct, sys; raise SystemExit(sys.version_info[:2] != (3, 13) or struct.calcsize('P') != 8)"
if errorlevel 1 goto failed
"%viewer_python%" -m pip install --disable-pip-version-check --only-binary=:all: -r "%~dp0requirements.txt"
if errorlevel 1 goto failed
"%viewer_python%" -m pip check
if errorlevel 1 goto failed
"%viewer_python%" -c "import numpy, OpenImageIO, PIL; from PyQt6.QtWidgets import QApplication; app = QApplication([])"
if errorlevel 1 goto failed

echo Setup complete. Double-click EXRLayerViewer.exe to open the viewer.
set "viewer_setup_exit=0"
goto finish

:failed
echo Setup failed. Check the error above and run this setup again.

:finish
if /i not "%~1"=="--no-pause" pause
exit /b %viewer_setup_exit%
