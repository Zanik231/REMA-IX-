@echo off
setlocal
scp -q -i C:\HyperV\landscope_vm_key -o BatchMode=yes C:\SharedFiles\REMA\outputs\landscope-cian-quality.tgz landscope67@172.28.0.10:/tmp/landscope-cian-quality.tgz
if errorlevel 1 exit /b 1
scp -q -i C:\HyperV\landscope_vm_key -o BatchMode=yes C:\SharedFiles\REMA\outputs\stage_cian_quality.sh landscope67@172.28.0.10:/tmp/codex-stage-cian-quality.sh
if errorlevel 1 exit /b 1
scp -q -i C:\HyperV\landscope_vm_key -o BatchMode=yes C:\SharedFiles\REMA\outputs\deploy-smoke.py landscope67@172.28.0.10:/tmp/codex-deploy-smoke.py
if errorlevel 1 exit /b 1
scp -q -i C:\HyperV\landscope_vm_key -o BatchMode=yes C:\SharedFiles\REMA\outputs\publish_full_for_dev.sh landscope67@172.28.0.10:/tmp/codex-publish-cian-quality.sh
if errorlevel 1 exit /b 1
ssh -i C:\HyperV\landscope_vm_key -o BatchMode=yes landscope67@172.28.0.10 "sh /tmp/codex-stage-cian-quality.sh" > C:\SharedFiles\REMA\outputs\cian-quality-deploy.log 2>&1
exit /b %ERRORLEVEL%
