@echo off
setlocal
cd /d C:\SharedFiles\REMA\Parser
call scripts\env.bat
"%PY%" -m unittest discover -s tests -p test_avito.py > ..\outputs\avito-session-tests.log 2>&1
if errorlevel 1 exit /b 1
"%PY%" -m unittest discover -s tests -p test_avito_screenshot_layout.py > ..\outputs\avito-session-layout-tests.log 2>&1
if errorlevel 1 exit /b 1
"%PY%" scripts\refresh_avito_media.py --delay 4 > ..\outputs\avito-cookie-refresh.log 2>&1
exit /b %ERRORLEVEL%
