@echo off
setlocal
cd /d C:\SharedFiles\REMA\Parser
call scripts\env.bat
"%PY%" ..\outputs\verify_avito_saved.py > ..\outputs\avito-saved-verification.log 2>&1
exit /b %ERRORLEVEL%
