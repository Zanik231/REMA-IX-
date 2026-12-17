@echo off
setlocal
scp -q -i C:\HyperV\landscope_vm_key -o BatchMode=yes C:\SharedFiles\REMA\outputs\screenshot-preview-frontend.tgz landscope67@172.28.0.10:/tmp/screenshot-preview-frontend.tgz
if errorlevel 1 exit /b 1
scp -q -i C:\HyperV\landscope_vm_key -o BatchMode=yes C:\SharedFiles\REMA\outputs\publish_preview.sh landscope67@172.28.0.10:/tmp/codex-publish-preview.sh
if errorlevel 1 exit /b 1
ssh -i C:\HyperV\landscope_vm_key -o BatchMode=yes landscope67@172.28.0.10 "sh /tmp/codex-publish-preview.sh" > C:\SharedFiles\REMA\outputs\preview-publish.log 2>&1
if errorlevel 1 exit /b 1
scp -q -i C:\HyperV\landscope_vm_key -o BatchMode=yes C:\SharedFiles\REMA\outputs\preview_sample.py landscope67@172.28.0.10:/tmp/preview_sample.py
if errorlevel 1 exit /b 1
ssh -i C:\HyperV\landscope_vm_key -o BatchMode=yes landscope67@172.28.0.10 "docker cp /tmp/preview_sample.py landscope-backend-backend-1:/tmp/preview_sample.py && docker exec landscope-backend-backend-1 python /tmp/preview_sample.py" > C:\SharedFiles\REMA\outputs\preview-sample.json 2>&1
exit /b %ERRORLEVEL%
