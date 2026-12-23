@echo off
setlocal
pushd "%~dp0" || exit /b 1
set "UV_PROJECT_ENVIRONMENT=.venv"
for %%T in (git.exe uv.exe node.exe npm.cmd) do (
    where %%T >nul 2>&1 || (
        echo Missing %%T. Install Git, uv and Node.js 24 with npm, then retry.
        goto failed
    )
)
echo [1/3] Installing Python dependencies...
uv sync --frozen --python 3.12 || goto failed
echo [2/3] Installing Web dependencies...
call npm.cmd --prefix frontend ci --no-audit --no-fund || goto failed
echo [3/3] Building Web UI...
".venv\Scripts\python.exe" -m archscope.frontend || goto failed
echo Setup complete. Run Start.bat.
popd
if /i not "%~1"=="--no-pause" pause
exit /b 0

:failed
echo Setup failed. Check the messages above and README.md.
popd
if /i not "%~1"=="--no-pause" pause
exit /b 1
