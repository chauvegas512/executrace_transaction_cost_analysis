@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Tao moi truong ao .venv ...
  python -m venv .venv
  if errorlevel 1 (
    echo Khong tim thay Python. Hay cai Python 3.11 tro len roi chay lai setup.bat
    pause
    exit /b 1
  )
)
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if not exist ".env" copy ".env.example" ".env" >nul
echo.
echo XONG cai dat. Buoc tiep theo: go   .\run all
pause
