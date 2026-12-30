@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto install
where py >nul 2>nul
if errorlevel 1 (
    python -m venv .venv
) else (
    py -3.12 -m venv .venv
)
if errorlevel 1 goto failed
:install
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto failed
if /i "%~1"=="groq" goto groq
echo Open http://127.0.0.1:8000 in your browser when startup completes.
".venv\Scripts\python.exe" -m uvicorn canarycrosscheck.api:create_app --factory --host 127.0.0.1 --port 8000
if errorlevel 1 goto failed
exit /b 0
:groq
".venv\Scripts\python.exe" -m scripts.groq_demo
if errorlevel 1 goto failed
exit /b 0
:failed
echo Startup failed. Check Python 3.12 and the error above.
pause
exit /b 1
