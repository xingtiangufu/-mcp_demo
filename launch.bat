@echo off
cd /d %~dp0
echo Source launch only. Avoid dist\StarLight_Assistant\StarLight_Assistant.exe because that package is outdated.
if exist "D:\conda\envs\mcp_demo\python.exe" (
  "D:\conda\envs\mcp_demo\python.exe" desktop_app.py
) else if exist "D:\anaconda3\envs\starlight\python.exe" (
  set "MCP_QT_API=pyqt5"
  "D:\anaconda3\envs\starlight\python.exe" desktop_app.py
) else (
  echo No supported Python environment found.
)
pause
