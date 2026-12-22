@echo off
setlocal
echo Запускаю сайт. Оставьте это окно открытым.
python "%~dp0landscope_preview.py"
if errorlevel 1 pause
