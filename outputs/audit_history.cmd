@echo off
scp -q -i C:\HyperV\landscope_vm_key -o BatchMode=yes C:\SharedFiles\REMA\outputs\audit_history.py landscope67@172.28.0.10:/tmp/audit_history.py
ssh -i C:\HyperV\landscope_vm_key -o BatchMode=yes landscope67@172.28.0.10 "docker cp /tmp/audit_history.py landscope-backend-backend-1:/tmp/audit_history.py && docker exec landscope-backend-backend-1 python /tmp/audit_history.py" > C:\SharedFiles\REMA\outputs\history-audit.json 2>&1
