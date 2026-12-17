@echo off
chcp 65001 >nul
setlocal
pushd "%~dp0"
if errorlevel 1 exit /b 1
echo Пересъёмка ru09 в едином формате: screenshot.png, до 10 фото, manifest.json и history.
echo Прежние изображения сохраняются в history. Цены в БД обновляются обычным сбором.
echo Снимок снимается внутри Chromium; открытый RDP не требуется. Qwen отключён для этого запуска.
call rema.bat --source ru09 --media --refresh-media --no-enrich-descriptions --threads 3 --no-removal-check %*
set "MEDIA_REFRESH_RC=%ERRORLEVEL%"
if "%~1"=="" pause
popd & exit /b %MEDIA_REFRESH_RC%
