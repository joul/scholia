@echo off
REM Scholia launcher (Windows). First run creates a virtual environment and installs dependencies.
cd /d "%~dp0"
where py >nul 2>nul && (set PY=py -3) || (set PY=python)
if not exist .venv (
  echo First run: creating virtual environment...
  %PY% -m venv .venv || (echo Python 3.10+ is required: https://www.python.org/downloads/ & pause & exit /b 1)
  .venv\Scripts\python -m pip install --upgrade pip -q
  .venv\Scripts\pip install -q -r requirements.txt
)
.venv\Scripts\python -m scholia %*
pause
