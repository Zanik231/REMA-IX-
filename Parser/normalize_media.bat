@echo off
chcp 65001 >nul
setlocal
pushd "%~dp0"
if errorlevel 1 exit /b 1
call scripts\env.bat
"%PY%" -u scripts\normalize_media.py --apply
set "MEDIA_LAYOUT_RC=%ERRORLEVEL%"
pause
popd & exit /b %MEDIA_LAYOUT_RC%
