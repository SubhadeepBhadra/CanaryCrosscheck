@echo off
setlocal
cd /d "%~dp0"
set "MODE=local"
if /i "%~1"=="groq" set "MODE=groq"
if /i "%~1"=="upload" set "MODE=upload"
set "GROQ_API_KEY="
set "GROQ_MODEL="
set "PYLAUNCHER_ALLOW_INSTALL="
set "PYLAUNCHER_ALWAYS_INSTALL="
py -3.14 -V >nul 2>nul
if not errorlevel 1 goto use314
python -I -c "import sys; sys.exit(not ((3,12) <= sys.version_info[:2] <= (3,14)))" >nul 2>nul
if not errorlevel 1 goto usepath
py -3.13 -V >nul 2>nul
if not errorlevel 1 goto use313
py -3.12 -V >nul 2>nul
if not errorlevel 1 goto use312
echo No compatible Python found. Run py --list and python --version in PowerShell.
pause
exit /b 1
:use314
py -3.14 -I start.py %MODE%
goto done
:usepath
python -I start.py %MODE%
goto done
:use313
py -3.13 -I start.py %MODE%
goto done
:use312
py -3.12 -I start.py %MODE%
:done
set "STATUS=%ERRORLEVEL%"
if not "%STATUS%"=="0" goto wait
if /i "%MODE%"=="upload" goto wait
exit /b 0
:wait
pause
exit /b %STATUS%
