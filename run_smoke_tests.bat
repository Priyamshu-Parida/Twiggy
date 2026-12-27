@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run start_local.bat once to install dependencies.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" tests\test_all.py
if errorlevel 1 goto failed
".venv\Scripts\python.exe" tests\genie.py
if errorlevel 1 goto failed
echo All automated tests passed.
pause
exit /b 0
:failed
echo One or more tests failed. See the output above.
pause
exit /b 1
