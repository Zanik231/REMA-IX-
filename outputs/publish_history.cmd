@echo off
setlocal
scp -q -i C:\HyperV\landscope_vm_key -o BatchMode=yes C:\SharedFiles\REMA\outputs\publish_full_for_dev.sh landscope67@172.28.0.10:/tmp/codex-publish-history.sh
if errorlevel 1 exit /b 1
ssh -i C:\HyperV\landscope_vm_key -o BatchMode=yes landscope67@172.28.0.10 "sh /tmp/codex-publish-history.sh" > C:\SharedFiles\REMA\outputs\history-publish.log 2>&1
if errorlevel 1 exit /b 1
scp -q -i C:\HyperV\landscope_vm_key -o BatchMode=yes C:\SharedFiles\REMA\outputs\start_release2_ui_test.sh landscope67@172.28.0.10:/tmp/codex-start-history-ui.sh
if errorlevel 1 exit /b 1
ssh -i C:\HyperV\landscope_vm_key -o BatchMode=yes landscope67@172.28.0.10 "sh /tmp/codex-start-history-ui.sh" > C:\SharedFiles\REMA\outputs\history-ui-server.log 2>&1
exit /b %ERRORLEVEL%
