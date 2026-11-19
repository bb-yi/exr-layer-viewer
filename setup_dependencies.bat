@echo off
setlocal
py -3.13 "%~dp0setup_dependencies.py"
set "viewer_setup_exit=%errorlevel%"
if not "%viewer_setup_exit%"=="0" echo Check your Python 3.13 x64 installation and the error above.
if /i not "%~1"=="--no-pause" pause
exit /b %viewer_setup_exit%
