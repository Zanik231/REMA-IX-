@echo off
setlocal
cd /d C:\SharedFiles\REMA\Parser
call scripts\env.bat
"%PY%" -m unittest discover -s tests -p test_cian_renovation.py > ..\outputs\renovation-alias-tests.log 2>&1
if errorlevel 1 exit /b 1
"%PY%" ..\outputs\recover_archive_finish.py --apply > ..\outputs\archive-finish-applied.log 2>&1
if errorlevel 1 exit /b 1
"%PY%" ..\outputs\check_refresh_completion.py > ..\outputs\refresh-completion.log 2>&1
exit /b %ERRORLEVEL%
