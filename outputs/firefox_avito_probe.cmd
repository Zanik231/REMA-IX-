@echo off
setlocal
cd /d C:\SharedFiles\REMA\Parser
call scripts\env.bat
"%PY%" -m pip install --disable-pip-version-check --target .avito-runtime "selenium>=4,<5" > ..\outputs\avito-firefox-install.log 2>&1
if errorlevel 1 exit /b 1
"%PY%" ..\outputs\firefox_avito_probe.py > ..\outputs\avito-firefox-probe.log 2>&1
exit /b %ERRORLEVEL%
