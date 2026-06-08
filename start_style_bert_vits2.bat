@echo off
setlocal
chcp 65001 >nul

set "PROJECT_DIR=%~dp0"
set "SBV2_DIR=%STYLE_BERT_VITS2_DIR%"

if "%SBV2_DIR%"=="" (
  echo [ERROR] STYLE_BERT_VITS2_DIR is not set.
  echo.
  echo Set it first, for example:
  echo   setx STYLE_BERT_VITS2_DIR "D:\AI\Style-Bert-VITS2"
  echo.
  echo Then open a new terminal and run this file again.
  pause
  exit /b 1
)

if not exist "%SBV2_DIR%\server_fastapi.py" (
  echo [ERROR] server_fastapi.py was not found under:
  echo   %SBV2_DIR%
  echo.
  echo Check STYLE_BERT_VITS2_DIR and make sure it points to your Style-Bert-VITS2 repo.
  pause
  exit /b 1
)

cd /d "%SBV2_DIR%"
echo [INFO] Starting Style-Bert-VITS2 FastAPI server from:
echo   %SBV2_DIR%
echo.
echo [INFO] Expected desktop config URL:
echo   http://127.0.0.1:5001
echo.
python server_fastapi.py

endlocal
