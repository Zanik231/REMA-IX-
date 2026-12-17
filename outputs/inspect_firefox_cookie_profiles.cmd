@echo off
setlocal
cd /d C:\SharedFiles\REMA\Parser
call scripts\env.bat
"%PY%" ..\outputs\inspect_firefox_cookie_profiles.py > ..\outputs\firefox-cookie-profiles.log 2>&1
exit /b %ERRORLEVEL%
