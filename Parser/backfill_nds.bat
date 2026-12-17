@echo off
chcp 65001 >nul
setlocal
pushd "%~dp0"
if errorlevel 1 exit /b 1
call scripts\env.bat
if not "%~1"=="" goto with_args
echo Заполнение НДС у всех сохранённых объявлений, где НДС не указан в БД.
echo Существующие значения НДС, цены и остальные поля не меняются.
echo Циан и Авито могут попросить вход или CAPTCHA в окне Chromium.
echo Подробный отчёт по каждому объявлению сохраняется в logs\vat-backfill_*.jsonl.
echo.
"%PY%" -u -m rema_parser.vat_backfill --apply --live --wait-seconds 600
set "VAT_RC=%ERRORLEVEL%"
echo.
echo Завершено. Код возврата: %VAT_RC%
pause
goto done

:with_args
"%PY%" -u -m rema_parser.vat_backfill %*
set "VAT_RC=%ERRORLEVEL%"
:done
popd
exit /b %VAT_RC%
