@echo off
setlocal
cd /d C:\SharedFiles\REMA\Parser
call scripts\env.bat
"%PY%" -m unittest discover -s tests -p test_media_store.py > ..\outputs\cian-manifest-tests.log 2>&1
if errorlevel 1 exit /b 1
"%PY%" -u scripts\refresh_cian_screenshots.py > ..\outputs\cian-refresh-resumed.log 2>&1
exit /b %ERRORLEVEL%
