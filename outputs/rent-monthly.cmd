@echo off
cd /d C:\SharedFiles\REMA\outputs
scp -q -i C:\HyperV\landscope_vm_key -o BatchMode=yes rent-monthly.patch rent-monthly.sh landscope67@172.28.0.10:/tmp/
if errorlevel 1 exit /b 1
ssh -i C:\HyperV\landscope_vm_key -o BatchMode=yes landscope67@172.28.0.10 "sh /tmp/rent-monthly.sh" > rent-monthly-result.log 2>&1
if errorlevel 1 exit /b 1
curl.exe --fail --insecure --connect-to 90.188.118.197:443:127.0.0.1:443 --max-time 15 -sS https://90.188.118.197/api/health
