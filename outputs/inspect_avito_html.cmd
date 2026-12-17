@echo off
setlocal
cd /d C:\SharedFiles\REMA\Parser
call scripts\env.bat
"%PY%" ..\outputs\inspect_avito_html.py > ..\outputs\avito-html-inspect.log 2>&1
exit /b %ERRORLEVEL%
