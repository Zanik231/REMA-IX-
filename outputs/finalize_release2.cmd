@echo off
setlocal
scp -q -i C:\HyperV\landscope_vm_key -o BatchMode=yes "C:\SharedFiles\REMA\landscope-full-for-dev (2)\DEPLOY-SERVER.md" landscope67@172.28.0.10:/opt/landscope-backend/DEPLOY-SERVER.md
if errorlevel 1 exit /b 1
scp -q -i C:\HyperV\landscope_vm_key -o BatchMode=yes C:\SharedFiles\REMA\outputs\finish_release2_vm.sh landscope67@172.28.0.10:/tmp/codex-finish-release2.sh
if errorlevel 1 exit /b 1
ssh -i C:\HyperV\landscope_vm_key -o BatchMode=yes landscope67@172.28.0.10 "sh /tmp/codex-finish-release2.sh" > C:\SharedFiles\REMA\outputs\release2-final-state.log 2>&1
if errorlevel 1 exit /b 1
call C:\SharedFiles\REMA\outputs\cleanup_release2_testdb.cmd
if errorlevel 1 exit /b 1
curl.exe --insecure --connect-to 90.188.118.197:443:127.0.0.1:443 --max-time 15 -sS https://90.188.118.197/api/health > C:\SharedFiles\REMA\outputs\release2-caddy-health.json
exit /b %ERRORLEVEL%
