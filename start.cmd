@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
if exist ".venv\Scripts\python.exe" if exist ".venv\field-label.ready" goto launch
echo Field Label - preparing a local Python 3.12 environment...
if not exist ".venv\Scripts\python.exe" (
    py -3.12 -m venv .venv
    if errorlevel 1 goto fail
)
".venv\Scripts\python.exe" -m pip install --only-binary=:all: -r requirements.txt
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -c "import main"
if errorlevel 1 goto fail
echo 1 > ".venv\field-label.ready"
:launch
".venv\Scripts\python.exe" main.py %*
if errorlevel 1 goto fail
exit /b 0
:fail
echo Could not launch Field Label. Check Python 3.12 x64 and the messages above.
pause
exit /b 1
