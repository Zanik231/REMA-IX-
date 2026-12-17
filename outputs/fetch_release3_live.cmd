@echo off
scp -q -i C:\HyperV\landscope_vm_key -o BatchMode=yes C:\SharedFiles\REMA\outputs\fetch_release3_live.sh landscope67@172.28.0.10:/tmp/fetch_release3_live.sh
if errorlevel 1 exit /b 1
ssh -i C:\HyperV\landscope_vm_key -o BatchMode=yes landscope67@172.28.0.10 "sh /tmp/fetch_release3_live.sh"
if errorlevel 1 exit /b 1
scp -q -i C:\HyperV\landscope_vm_key -o BatchMode=yes landscope67@172.28.0.10:/tmp/release3-live-code.tgz C:\SharedFiles\REMA\outputs\release3-live-code.tgz
exit /b %ERRORLEVEL%
