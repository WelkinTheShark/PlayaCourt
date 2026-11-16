@echo off
rem Playa Court Studio. Double-click to start; close this window to stop.
rem First run: makes a private Python environment (private\.venv) and installs what the tools need.
rem   studio.bat           Google Sheet (needs private\config.toml and private\secrets\)
rem   studio.bat --local   local data in private\data\ (no Google needed)
setlocal
cd /d "%~dp0.."
set "VENV=private\.venv"
if not exist "%VENV%\Scripts\python.exe" (
  echo Setting up Python for the Studio. This takes a minute, once.
  py -3.12 -m venv "%VENV%" 2>nul || py -3 -m venv "%VENV%" || python -m venv "%VENV%"
  if not exist "%VENV%\Scripts\python.exe" (
    echo Could not create the Python environment. Install Python 3.11 or newer from python.org and try again.
    pause
    exit /b 1
  )
)
"%VENV%\Scripts\python.exe" -c "import playwright, PIL, googleapiclient, google_auth_oauthlib" 2>nul
if errorlevel 1 (
  echo Installing the Studio's Python packages...
  "%VENV%\Scripts\python.exe" -m pip install -q --disable-pip-version-check -r tools\requirements.txt
  if errorlevel 1 (
    echo Installing packages failed. Check your internet connection and try again.
    pause
    exit /b 1
  )
)
"%VENV%\Scripts\python.exe" tools\studio.py %*
if errorlevel 1 pause
endlocal
