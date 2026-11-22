@echo off
rem Start Hertzmes. First run creates the Python environment.
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    python -m venv .venv || goto :fail
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto :fail
)
start "" ".venv\Scripts\pythonw.exe" -m hertzmes
exit /b 0
:fail
echo Setup failed. Python 3.11 or newer must be installed and on PATH.
pause
