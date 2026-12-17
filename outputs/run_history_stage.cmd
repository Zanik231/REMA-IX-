@echo off
setlocal
scp -q -i C:\HyperV\landscope_vm_key -o BatchMode=yes C:\SharedFiles\REMA\outputs\landscope-history-fix.tgz landscope67@172.28.0.10:/tmp/landscope-history-fix.tgz
if errorlevel 1 exit /b 1
scp -q -i C:\HyperV\landscope_vm_key -o BatchMode=yes C:\SharedFiles\REMA\outputs\release2-testdb.json landscope67@172.28.0.10:/tmp/release2-testdb.json
if errorlevel 1 exit /b 1
scp -q -i C:\HyperV\landscope_vm_key -o BatchMode=yes C:\SharedFiles\REMA\outputs\deploy-smoke.py landscope67@172.28.0.10:/tmp/codex-deploy-smoke.py
if errorlevel 1 exit /b 1
scp -q -i C:\HyperV\landscope_vm_key -o BatchMode=yes C:\SharedFiles\REMA\outputs\real_history_smoke.py landscope67@172.28.0.10:/tmp/real_history_smoke.py
if errorlevel 1 exit /b 1
scp -q -i C:\HyperV\landscope_vm_key -o BatchMode=yes C:\SharedFiles\REMA\outputs\stage_history_fix.sh landscope67@172.28.0.10:/tmp/codex-stage-history.sh
if errorlevel 1 exit /b 1
ssh -i C:\HyperV\landscope_vm_key -o BatchMode=yes landscope67@172.28.0.10 "sh /tmp/codex-stage-history.sh" > C:\SharedFiles\REMA\outputs\history-stage.log 2>&1
exit /b %ERRORLEVEL%
