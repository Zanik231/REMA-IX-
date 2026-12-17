@echo off
setlocal
scp -q -i C:\HyperV\landscope_vm_key -o BatchMode=yes C:\SharedFiles\REMA\outputs\final_cian_inventory.py landscope67@172.28.0.10:/tmp/final_cian_inventory.py
if errorlevel 1 exit /b 1
ssh -i C:\HyperV\landscope_vm_key -o BatchMode=yes landscope67@172.28.0.10 "docker cp /tmp/final_cian_inventory.py landscope-backend-backend-1:/tmp/final_cian_inventory.py && docker exec landscope-backend-backend-1 python /tmp/final_cian_inventory.py" > C:\SharedFiles\REMA\outputs\cian-final-inventory.json 2>&1
exit /b %ERRORLEVEL%
