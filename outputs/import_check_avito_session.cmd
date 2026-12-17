@echo off
setlocal
cd /d C:\SharedFiles\REMA\Parser
call scripts\env.bat
"%PY%" scripts\import_avito_firefox_cookies.py > ..\outputs\avito-cookie-import.log 2>&1
if errorlevel 1 exit /b 1
"%PY%" ..\outputs\check_avito_imported_session.py > ..\outputs\avito-imported-session-check.log 2>&1
exit /b %ERRORLEVEL%
