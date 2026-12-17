@echo off
setlocal
echo Запускаю сайт. Оставьте это окно открытым.
set "PREVIEW_PYTHON=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if exist "%PREVIEW_PYTHON%" (
    "%PREVIEW_PYTHON%" "%~dp0landscope_preview.py"
) else (
    py -3 "%~dp0landscope_preview.py"
)
if errorlevel 1 pause
