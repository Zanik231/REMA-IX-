@echo off
chcp 65001 >nul
setlocal
pushd "%~dp0"
if errorlevel 1 exit /b 1
call scripts\env.bat
echo Adding original capture dates to Cian screenshots.
echo Stop the parser before running this script.
echo Originals will be saved in backup\cian-screenshot-dates-...
"%PY%" -u scripts\stamp_cian_screenshots.py --apply %*
set "CIAN_STAMP_RC=%ERRORLEVEL%"
pause
popd & exit /b %CIAN_STAMP_RC%
