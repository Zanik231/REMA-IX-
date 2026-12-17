@echo off
setlocal
scp -q -i C:\HyperV\landscope_vm_key -o BatchMode=yes C:\SharedFiles\REMA\outputs\check_cian_quality_live.py landscope67@172.28.0.10:/tmp/check_cian_quality_live.py
if errorlevel 1 exit /b 1
ssh -i C:\HyperV\landscope_vm_key -o BatchMode=yes landscope67@172.28.0.10 "docker cp /tmp/check_cian_quality_live.py landscope-backend-backend-1:/tmp/check_cian_quality_live.py && docker exec landscope-backend-backend-1 python /tmp/check_cian_quality_live.py" > C:\SharedFiles\REMA\outputs\cian-quality-live.json 2>&1
exit /b %ERRORLEVEL%
