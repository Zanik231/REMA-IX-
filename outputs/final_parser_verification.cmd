@echo off
setlocal
cd /d C:\SharedFiles\REMA\Parser
call scripts\env.bat
"%PY%" ..\outputs\final_parser_verification.py > ..\outputs\parser-final-verification.log 2>&1
exit /b %ERRORLEVEL%
