@echo off
scp -q -i C:\HyperV\landscope_vm_key -o BatchMode=yes C:\SharedFiles\REMA\outputs\pagination-frontend.tgz landscope67@172.28.0.10:/tmp/pagination-frontend.tgz
if errorlevel 1 exit /b 1
scp -q -i C:\HyperV\landscope_vm_key -o BatchMode=yes C:\SharedFiles\REMA\outputs\publish_pagination.sh landscope67@172.28.0.10:/tmp/publish_pagination.sh
if errorlevel 1 exit /b 1
ssh -i C:\HyperV\landscope_vm_key -o BatchMode=yes landscope67@172.28.0.10 "sh /tmp/publish_pagination.sh" > C:\SharedFiles\REMA\outputs\pagination-publish.log 2>&1
exit /b %ERRORLEVEL%
