@echo off
scp -q -i C:\HyperV\landscope_vm_key -o BatchMode=yes C:\SharedFiles\REMA\outputs\publish_release3_frontend.sh landscope67@172.28.0.10:/tmp/publish_release3_frontend.sh
if errorlevel 1 exit /b 1
scp -q -i C:\HyperV\landscope_vm_key -o BatchMode=yes C:\SharedFiles\REMA\outputs\release3-live-hashes.json landscope67@172.28.0.10:/tmp/release3-live-hashes.json
if errorlevel 1 exit /b 1
ssh -i C:\HyperV\landscope_vm_key -o BatchMode=yes landscope67@172.28.0.10 "sh /tmp/publish_release3_frontend.sh" > C:\SharedFiles\REMA\outputs\release3-publish.log 2>&1
if errorlevel 1 exit /b 1
set "RELEASE3_TEST_BASE=http://172.28.0.10"
call C:\SharedFiles\REMA\outputs\release3_browser_check.cmd
if errorlevel 1 exit /b 1
curl.exe --fail --insecure --connect-to 90.188.118.197:443:127.0.0.1:443 --max-time 15 -sS https://90.188.118.197/api/health > C:\SharedFiles\REMA\outputs\release3-https-health.json
exit /b %ERRORLEVEL%
