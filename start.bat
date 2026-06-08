@echo off
chcp 65001 >nul 2>&1
setlocal
cd /d "%~dp0"

set "PRIMARY_PY=D:\conda\envs\mcp_demo\python.exe"
set "FALLBACK_PY=D:\anaconda3\envs\starlight\python.exe"
set "STARLIGHT_PY="
set "MCP_QT_API=pyqt6"

echo.
echo Starlight Assistant Launcher
echo.

if exist "%PRIMARY_PY%" (
    set "STARLIGHT_PY=%PRIMARY_PY%"
) else if exist "%FALLBACK_PY%" (
    set "STARLIGHT_PY=%FALLBACK_PY%"
    set "MCP_QT_API=pyqt5"
)

if not defined STARLIGHT_PY (
    echo [Error] No supported Python environment found.
    echo Expected one of:
    echo   %PRIMARY_PY%
    echo   %FALLBACK_PY%
    echo.
    pause
    exit /b 1
)

if not exist ".env" (
    if exist ".env.example" (
        copy /y ".env.example" ".env" >nul
    )
)

echo [1/3] Launching source desktop app...
start "" "%STARLIGHT_PY%" desktop_app.py

echo [2/3] Do not use dist\StarLight_Assistant\StarLight_Assistant.exe.
echo       That package is older and has broken local Whisper startup.

echo [3/3] Manual commands:
echo "%STARLIGHT_PY%" desktop_app.py
echo "%STARLIGHT_PY%" build.py
echo.
pause
