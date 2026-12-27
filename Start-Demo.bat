@echo off
setlocal
cd /d "%~dp0"
set ASSISTANT_MODE=preview
set OTP_MODE=demo
set "DATA_DIR=%CD%\data"
set CHATBOT_API_KEY=
set PYTHON_DOTENV_DISABLED=1
if not exist ".preview\Scripts\python.exe" (
  py -3.12 -m venv .preview
  if errorlevel 1 python -m venv .preview
)
if not exist ".preview\Scripts\python.exe" goto fail
".preview\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto fail
echo Open http://127.0.0.1:8000/ and use fictional details only.
".preview\Scripts\python.exe" run.py --open
if errorlevel 1 goto fail
exit /b 0
:fail
echo Check Python 3.12, your internet connection, and whether port 8000 is in use.
pause
exit /b 1
