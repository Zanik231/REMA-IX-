@echo off
setlocal
scp -q -i C:\HyperV\landscope_vm_key -o BatchMode=yes C:\SharedFiles\REMA\outputs\preview_sample.py landscope67@172.28.0.10:/tmp/preview_sample.py
if errorlevel 1 exit /b 1
ssh -i C:\HyperV\landscope_vm_key -o BatchMode=yes landscope67@172.28.0.10 "docker cp /tmp/preview_sample.py landscope-backend-backend-1:/tmp/preview_sample.py && docker exec landscope-backend-backend-1 python /tmp/preview_sample.py 296009319" > C:\SharedFiles\REMA\outputs\preview-sample.json 2>&1
if errorlevel 1 exit /b 1
call C:\SharedFiles\REMA\outputs\run_preview_browser_check.cmd
exit /b %ERRORLEVEL%
