@echo off
chcp 65001 >nul
setlocal
pushd "%~dp0"
if errorlevel 1 exit /b 1
call scripts\env.bat
set "REMA_COLLECT_FROM_COMMAND_LINE="
if not "%~1"=="" (
    set "REMA_COLLECT_FROM_COMMAND_LINE=1"
    goto run_collect
)

:menu
cls
echo ============================================================
echo  REMA Parser
echo  PostgreSQL: %DB_USER%@%DB_HOST%:%DB_PORT%/%DB_NAME%
echo ============================================================
echo.
echo  СБОР ОБЪЯВЛЕНИЙ
echo    1  Собрать объявления — выбрать площадки
echo    2  Доснять скриншоты объявлений ru09 из базы
echo.
echo  ВЫГРУЗКИ
echo    6  Полная выгрузка БД с историей цен
echo.
echo  УПРАВЛЕНИЕ БД
echo    7  Установить зависимости, Chromium и создать БД, если её нет
echo    8  Сводка по БД
echo    9  Пересоздать таблицы REMA
echo    B  Создать бэкап БД
echo    G  Заполнить координаты адресов — Geoapify
echo.
echo    0  Выход
echo.
choice /c 0126789BG /n /m "Выберите пункт: "
if errorlevel 255 goto exit
if errorlevel 9 goto geocode_addresses
if errorlevel 8 goto backup_database
if errorlevel 7 goto recreate
if errorlevel 6 goto summary
if errorlevel 5 goto init
if errorlevel 4 goto export_database
if errorlevel 3 goto screenshots_from_db
if errorlevel 2 goto collect
goto exit

:screenshots_from_db
"%PY%" -u -m rema_parser --screenshots-from-db
goto result

:init
call scripts\init.bat
goto result

:recreate
echo Будут удалены объявления и история цен REMA. Сначала сделайте резервную копию.
setlocal EnableDelayedExpansion
set "CONFIRM="
set /p "CONFIRM=Введите RECREATE для подтверждения: "
if not "!CONFIRM!"=="RECREATE" (
    endlocal
    goto menu
)
endlocal
call scripts\init.bat recreate
goto result

:collect
cls
echo ============================================================
echo  Источник объявлений
echo ============================================================
echo    1  ru09 с медиа
echo    2  Авито
echo    3  Циан
echo    4  Все три площадки: RU09, Авито и Циан
echo    5  Циан и Авито вместе
echo    0  Назад
echo.
choice /c 012345 /n /m "Выбери источник: "
if errorlevel 255 goto menu
if errorlevel 6 goto collect_pair
if errorlevel 5 goto collect_all
if errorlevel 4 goto collect_cian
if errorlevel 3 goto collect_avito
if errorlevel 2 goto collect_ru09
goto menu

:collect_ru09
call :run_collect --source ru09 --media
goto result

:collect_avito
echo Откроется Chromium. Если Авито покажет проверку, пройдите её в открывшемся окне.
call :run_collect --source avito --avito-browser
goto result

:collect_cian
echo Откроется Chromium. Поворотная CAPTCHA проверяется локальной моделью.
echo Если модель сомневается, пройдите проверку вручную в этом окне.
call :run_collect --source cian --cian-local-captcha
goto result

:collect_pair
call :run_collect --source cian-avito --avito-browser
goto result

:collect_all
call :run_collect --source all --avito-browser --media
goto result

:summary
"%PY%" scripts\db_admin.py --summary
goto result

:backup_database
"%PY%" -m rema_parser.backup
goto result

:export_database
call scripts\export_db.bat
goto result

:geocode_addresses
call scripts\geocode_addresses.bat
goto result

:result
if errorlevel 1 echo Операция завершилась с ошибкой. Подробности выше.
echo.
pause
goto menu

:exit
popd
exit /b 0

:run_collect
setlocal
if not exist "logs" mkdir "logs"
set "TS="
for /f %%T in ('powershell -NoProfile -Command "Get-Date -Format yyyy-MM-dd_HH-mm-ss"') do set "TS=%%T"
if not defined TS set "TS=last"
set "LOG=logs\collect_%TS%.log"
echo Сбор объявлений в %DB_NAME%. Лог: %LOG%
set "REMA_ENRICH_DURING_COLLECT=1"
"%PY%" -u -m rema_parser --pages %PAGES% %* > "%LOG%" 2>&1
set "RC=%ERRORLEVEL%"
powershell -NoProfile -Command "Get-Content -LiteralPath '%LOG%' -Tail 5 -Encoding UTF8"
if defined REMA_COLLECT_FROM_COMMAND_LINE popd
exit /b %RC%
