@echo off
chcp 65001 >nul
setlocal
pushd "%~dp0"
if errorlevel 1 exit /b 1
call scripts\env.bat
if /i "%~1"=="full" goto full_command

:menu
cls
echo ============================================================
echo  REMA Parser — тесты
echo ============================================================
echo.
echo    2  Пробный сбор с ru09 без БД             [CSV, JSON, XLSX]
echo    3  Пробный сбор с ru09 с записью в БД    [CSV, JSON, XLSX]
echo       Пункты 2 и 3: до 20 продаж и 20 аренд каждый.
echo    T  Тест Qwen — сбор и обработка 25 объявлений ru09 без БД [XLSX]
echo    F  Полный цикл 25 объявлений ru09 — БД, медиа, Qwen и выгрузка
echo.
echo    0  Выход
echo.
choice /c 023TF /n /m "Выберите пункт: "
if errorlevel 255 goto exit
if errorlevel 5 goto full_sample
if errorlevel 4 goto export_qwen_sample
if errorlevel 3 goto sample_db
if errorlevel 2 goto sample
goto exit

:sample
"%PY%" -m rema_parser --limit 20 --no-db --export ru09/sample
goto result

:sample_db
"%PY%" -m rema_parser --limit 20 --export ru09/sample_saved
goto result

:export_qwen_sample
"%PY%" -m rema_parser.qwen_sample
goto result

:full_sample
"%PY%" -u -m rema_parser.full_cycle_sample
goto result

:full_command
"%PY%" -u -m rema_parser.full_cycle_sample %2
set "REMA_TEST_EXIT=%ERRORLEVEL%"
popd
exit /b %REMA_TEST_EXIT%

:result
if errorlevel 1 echo Операция завершилась с ошибкой. Подробности выше.
echo.
pause
goto menu

:exit
popd
exit /b 0
