@echo off
setlocal
pushd "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" goto setup
if not exist "src\archscope\static\app.js" goto setup
if not exist "src\archscope\static\app.css" goto setup
echo ArchScope - http://127.0.0.1:8765/ - Press Ctrl+C to stop.
".venv\Scripts\python.exe" -m archscope.web --environment company --open-browser
if errorlevel 1 goto failed
popd
exit /b 0

:setup
echo Run Setup.bat first.
:failed
popd
pause
exit /b 1
