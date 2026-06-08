Option Explicit

Dim shell
Dim repoDir
Dim guiPythonwExe
Dim guiLog
Dim guiCommand

Set shell = CreateObject("WScript.Shell")

repoDir = "C:\Users\33059\Desktop\mcp_demo\mcp_demo"
guiPythonwExe = "D:\anaconda3\envs\starlight\pythonw.exe"
guiLog = repoDir & "\launcher_gui.log"

guiCommand = "cmd /c " & _
    """set ""DESKTOP_APP_PORT=8765""" & _
    " && set ""DESKTOP_APP_URL=http://127.0.0.1:8765/""" & _
    " && set ""DESKTOP_BACKEND_PYTHON=D:\conda\envs\mcp_demo\python.exe""" & _
    " && set ""MCP_QT_API=pyqt5""" & _
    " && cd /d """ & repoDir & """" & _
    " && """ & guiPythonwExe & """ desktop_app.py >> """ & guiLog & """ 2>&1"""

shell.Run guiCommand, 0, False
