@echo off
scp -q -i C:\HyperV\landscope_vm_key -o BatchMode=yes C:\SharedFiles\REMA\outputs\release3-frontend-merged.tgz landscope67@172.28.0.10:/tmp/release3-frontend-merged.tgz
if errorlevel 1 exit /b 1
scp -q -i C:\HyperV\landscope_vm_key -o BatchMode=yes C:\SharedFiles\REMA\outputs\restage_release3.sh landscope67@172.28.0.10:/tmp/restage_release3.sh
if errorlevel 1 exit /b 1
ssh -i C:\HyperV\landscope_vm_key -o BatchMode=yes landscope67@172.28.0.10 "sh /tmp/restage_release3.sh" > C:\SharedFiles\REMA\outputs\release3-restage.log 2>&1
if errorlevel 1 exit /b 1
call C:\SharedFiles\REMA\outputs\release3_browser_check.cmd
exit /b %ERRORLEVEL%
