@echo off
setlocal
pushd "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" goto setup
echo ArchScope - Press Ctrl+C to stop.
".venv\Scripts\python.exe" -m archscope.web --environment company --open-browser
if errorlevel 1 (
    echo Start failed. Check the build log and stop any previous ArchScope on port 8765.
    goto failed
)
popd
exit /b 0

:setup
echo Run Setup.bat first.
:failed
popd
pause
exit /b 1
