@echo off
if /i "%~1"=="--check-video" goto diagnostic
if /i "%~1"=="--profile-video" goto diagnostic
start "" "%~dp0pythonw.exe" "%~dp0portable.py" %*
exit /b
:diagnostic
"%~dp0python.exe" "%~dp0portable.py" %*
