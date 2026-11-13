@echo off
chcp 65001 >nul
setlocal
pushd "%~dp0"
if errorlevel 1 exit /b 1
call scripts\env.bat

:menu
cls
echo ============================================================
echo  REMA Parser
echo  PostgreSQL: %DB_USER%@%DB_HOST%:%DB_PORT%/%DB_NAME%
echo ============================================================
echo.
echo  СБОР ОБЪЯВЛЕНИЙ
echo    1  Полный сбор с записью в БД — выбор источника
echo.
echo  ВЫГРУЗКИ
echo    2  Пробный сбор с ru09 без БД             [CSV, JSON, XLSX]
echo    3  Пробный сбор с ru09 с записью в БД    [CSV, JSON, XLSX]
echo    4  Объявления из БД, как в пунктах 2 и 3  [CSV, JSON, XLSX]
echo    5  Объявления из БД с русскими колонками [CSV, JSON, XLSX]
echo    6  Полная выгрузка БД с историей цен
echo    T  Тест Qwen — 25 объявлений ru09 до и после [XLSX]
echo       Пробный сбор: до 20 продаж и 20 аренд.
echo.
echo  УПРАВЛЕНИЕ БД
echo    7  Установить зависимости и создать БД, если её нет
echo    8  Сводка по БД
echo    9  Пересоздать таблицы REMA
echo    B  Создать бэкап БД
echo    Q  Обработать очередь описаний через Qwen
echo.
echo    0  Выход
echo.
choice /c 0123456789BQT /n /m "Выберите пункт: "
if errorlevel 255 goto exit
if errorlevel 13 goto export_qwen_sample
if errorlevel 12 goto enrich_descriptions
if errorlevel 11 goto backup_database
if errorlevel 10 goto recreate
if errorlevel 9 goto summary
if errorlevel 8 goto init
if errorlevel 7 goto export_database
if errorlevel 6 goto export_listings_ru
if errorlevel 5 goto export_listings
if errorlevel 4 goto sample_db
if errorlevel 3 goto sample
if errorlevel 2 goto collect
goto exit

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

:sample
"%PY%" -m rema_parser --limit 20 --no-db --export ru09/sample
goto result

:sample_db
"%PY%" -m rema_parser --limit 20 --export ru09/sample_saved
goto result

:collect
cls
echo ============================================================
echo  Источник объявлений
echo ============================================================
echo    1  ru09
echo    2  Авито
echo    3  Циан
echo    4  Все источники
echo    0  Назад
echo.
choice /c 01234 /n /m "Выбери источник: "
if errorlevel 255 goto menu
if errorlevel 5 goto collect_all
if errorlevel 4 goto collect_cian
if errorlevel 3 goto collect_avito
if errorlevel 2 goto collect_ru09
goto menu

:collect_ru09
call scripts\collect.bat --source ru09
goto result

:collect_avito
call scripts\collect.bat --source avito
goto result

:collect_cian
call scripts\collect.bat --source cian
goto result

:collect_all
call scripts\collect.bat --source all
goto result

:summary
"%PY%" scripts\db_admin.py --summary
goto result

:backup_database
"%PY%" -m rema_parser.backup
goto result

:enrich_descriptions
"%PY%" -m rema_parser --ai-only --ai-debug
goto result

:export_qwen_sample
"%PY%" -m rema_parser.qwen_sample
goto result

:export_database
call scripts\export_db.bat
goto result

:export_listings
call scripts\export_db.bat --listings
goto result

:export_listings_ru
call scripts\export_db.bat --listings-ru
goto result

:result
if errorlevel 1 echo Операция завершилась с ошибкой. Подробности выше.
echo.
pause
goto menu

:exit
popd
exit /b 0
