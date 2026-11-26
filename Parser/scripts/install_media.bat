@echo off
setlocal
call "%~dp0env.bat"
if errorlevel 1 exit /b 1
"%PY%" -m pip install -r requirements.txt
if errorlevel 1 exit /b 1
"%PY%" -m playwright install chromium --no-shell
exit /b %ERRORLEVEL%
