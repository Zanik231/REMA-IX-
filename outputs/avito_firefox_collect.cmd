@echo off
setlocal
cd /d C:\SharedFiles\REMA\Parser
call scripts\env.bat
"%PY%" ..\outputs\avito_firefox_collect.py > ..\outputs\avito-firefox-collection.log 2>&1
exit /b %ERRORLEVEL%
