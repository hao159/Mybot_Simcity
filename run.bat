@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Không tìm thấy .venv trong thư mục này.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m mybot %*
if errorlevel 1 pause
