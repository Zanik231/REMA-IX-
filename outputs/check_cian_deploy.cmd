@echo off
setlocal
ssh -i C:\HyperV\landscope_vm_key -o BatchMode=yes landscope67@172.28.0.10 "docker ps --format '{{.Names}} {{.Status}}'; cat /opt/landscope-backend/DEPLOYED_RELEASE; curl --max-time 10 -fsS http://127.0.0.1/api/health; docker logs --tail 25 landscope-backend-backend-1" > C:\SharedFiles\REMA\outputs\cian-live-check.log 2>&1
exit /b %ERRORLEVEL%
