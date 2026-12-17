@echo off
setlocal
cd /d C:\SharedFiles\REMA\Parser
call scripts\env.bat
"%PY%" -m unittest discover -s tests -p test_avito_cookie_import.py > ..\outputs\avito-cookie-import-tests.log 2>&1
if errorlevel 1 exit /b 1
"%PY%" -m unittest discover -s tests -p test_avito_screenshot_layout.py > ..\outputs\avito-session-layout-tests.log 2>&1
if errorlevel 1 exit /b 1
"%PY%" ..\outputs\verify_avito_cookie_refresh.py > ..\outputs\avito-cookie-refresh-verification.log 2>&1
if errorlevel 1 exit /b 1
powershell -NoProfile -File C:\SharedFiles\REMA\outputs\cleanup_avito_browser_tasks.ps1
exit /b %ERRORLEVEL%
