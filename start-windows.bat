@echo off
REM OmicScout - first run sets everything up, then opens the app.
cd /d "%~dp0"
where py >nul 2>nul && (set PY=py -3) || (set PY=python)
if not exist ".venv\Scripts\python.exe" (
  echo Creating a private Python environment...
  %PY% -m venv .venv || (echo Python 3.9+ is required: https://www.python.org/downloads/ & pause & exit /b 1)
  ".venv\Scripts\python.exe" -m pip install --upgrade pip
  ".venv\Scripts\python.exe" -m pip install -e ".[standard]" || (pause & exit /b 1)
  REM The separate window is optional: if it cannot be installed, OmicScout opens in the browser.
  ".venv\Scripts\python.exe" -m pip install "pywebview>=5" || echo Window support not installed; using the browser instead.
)
start "" ".venv\Scripts\pythonw.exe" -m omicscout.desktop
