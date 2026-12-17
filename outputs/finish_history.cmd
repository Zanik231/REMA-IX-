@echo off
setlocal
scp -q -i C:\HyperV\landscope_vm_key -o BatchMode=yes C:\SharedFiles\REMA\outputs\finish_history_vm.sh landscope67@172.28.0.10:/tmp/codex-finish-history.sh
if errorlevel 1 exit /b 1
ssh -i C:\HyperV\landscope_vm_key -o BatchMode=yes landscope67@172.28.0.10 "sh /tmp/codex-finish-history.sh" > C:\SharedFiles\REMA\outputs\history-final-state.log 2>&1
if errorlevel 1 exit /b 1
call C:\SharedFiles\REMA\outputs\cleanup_release2_testdb.cmd
if errorlevel 1 exit /b 1
curl.exe --insecure --connect-to 90.188.118.197:443:127.0.0.1:443 --max-time 15 -sS https://90.188.118.197/api/health > C:\SharedFiles\REMA\outputs\history-caddy-health.json
exit /b %ERRORLEVEL%
