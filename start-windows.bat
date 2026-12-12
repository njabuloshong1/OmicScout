@echo off
REM OmicScout - the first run sets everything up and adds Desktop and Start menu shortcuts.
REM After that, open OmicScout from those shortcuts (or pin it to the taskbar).
cd /d "%~dp0"
where py >nul 2>nul && (set PY=py -3) || (set PY=python)
if not exist ".venv\Scripts\python.exe" (
  echo Creating a private Python environment, this takes a few minutes the first time...
  %PY% -m venv .venv || (echo Python 3.10+ is required: https://www.python.org/downloads/ & pause & exit /b 1)
  ".venv\Scripts\python.exe" -m pip install --upgrade pip
  ".venv\Scripts\python.exe" -m pip install -e ".[standard]" || (pause & exit /b 1)
  REM The separate window is optional: if it cannot be installed, OmicScout opens in the browser.
  ".venv\Scripts\python.exe" -m pip install "pywebview>=5" || echo Window support not installed; using the browser instead.
)
if not exist "%APPDATA%\Microsoft\Windows\Start Menu\Programs\OmicScout.lnk" (
  echo Adding OmicScout to your Desktop and Start menu...
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0packaging\create-shortcuts.ps1"
)
start "" ".venv\Scripts\pythonw.exe" -m omicscout.desktop
