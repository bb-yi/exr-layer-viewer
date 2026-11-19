@echo off
setlocal

py -3.13 -c "import OpenImageIO, numpy, PIL; from PyQt6 import QtWidgets" >nul 2>&1
if errorlevel 1 (
  echo EXR Layer Viewer requires Python 3.13, PyQt6, OpenImageIO, NumPy, and Pillow.
  echo Install them with: py -3.13 -m pip install -r "%~dp0requirements.txt"
  pause
  exit /b 1
)

start "" pyw -3.13 "%~dp0app.pyw" %*
exit /b 0
