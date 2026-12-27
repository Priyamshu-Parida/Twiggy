@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Creating Python virtual environment...
  py -3 -m venv .venv
  if errorlevel 1 (
    echo Python 3.11 or newer is required. Your installed Python 3.12 should work. Check with: py --list
    pause
    exit /b 1
  )
)
echo Installing or checking dependencies...
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
  echo Dependency installation failed. Check your internet connection and Python version.
  pause
  exit /b 1
)
if not defined BASE_URL set BASE_URL=http://127.0.0.1:8000
if not defined DB set DB=%CD%\twiggy.db
echo Starting Twiggy Genie at http://127.0.0.1:8000
".venv\Scripts\python.exe" -m uvicorn server:app --host 127.0.0.1 --port 8000 --reload
pause
