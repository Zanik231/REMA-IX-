@echo off
chcp 65001 >nul
setlocal
call "%~dp0env.bat"
rem init.bat preserves existing tables. init.bat recreate deletes REMA data.
if not "%~1"=="" if /i not "%~1"=="recreate" exit /b 1
if /i "%~1"=="recreate" (
    "%PY%" -m pip install -r requirements.txt
    if errorlevel 1 exit /b 1
    "%PY%" scripts\db_admin.py --recreate
) else (
    call "%~dp0install_media.bat"
    if errorlevel 1 exit /b 1
    "%PY%" scripts\db_admin.py
)
exit /b %ERRORLEVEL%
