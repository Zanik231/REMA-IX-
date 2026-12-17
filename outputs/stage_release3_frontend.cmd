@echo off
scp -q -i C:\HyperV\landscope_vm_key -o BatchMode=yes C:\SharedFiles\REMA\outputs\release3-frontend.tgz landscope67@172.28.0.10:/tmp/release3-frontend.tgz
if errorlevel 1 exit /b 1
scp -q -i C:\HyperV\landscope_vm_key -o BatchMode=yes C:\SharedFiles\REMA\outputs\stage_release3_frontend.sh landscope67@172.28.0.10:/tmp/stage_release3_frontend.sh
if errorlevel 1 exit /b 1
ssh -i C:\HyperV\landscope_vm_key -o BatchMode=yes landscope67@172.28.0.10 "sh /tmp/stage_release3_frontend.sh" > C:\SharedFiles\REMA\outputs\release3-stage.log 2>&1
exit /b %ERRORLEVEL%
