@echo off
chcp 65001 >nul
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0"
if errorlevel 1 exit /b 1
call scripts\env.bat
if errorlevel 1 goto failed_config
if /i "%~1"=="--check" goto check_cli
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
echo  БЫСТРЫЙ ЗАПУСК
echo    3  Полный сбор в БД — ru09, Авито, Циан, фото, снимки, Qwen
echo       Все страницы. С ключом Geoapify — заполнение координат
echo    4  Проверить настройки и Chromium без подключения к сайтам и БД
echo    5  Проба без БД — по 1 карточке из раздела, медиа в exports\trial
echo    C  Обновить вход в Циан для службы Windows
echo    S  Инструкция по запуску службы Windows
echo    L  Открыть папку журналов
echo.
echo  ПЛОЩАДКИ И МЕДИА
echo    1  Выбрать площадки или войти в Циан
echo    2  Доснять скриншоты объявлений ru09 из базы
echo    M  Привести папки media к единому формату
echo    R  Переснять ru09 в новом формате с фотографиями
echo.
echo  БАЗА ДАННЫХ
echo    6  Полная выгрузка БД с историей цен
echo    7  Установить зависимости, Chromium и создать БД, если её нет
echo    8  Сводка по БД
echo    9  Пересоздать таблицы REMA с удалением данных
echo    B  Создать бэкап БД
echo    G  Заполнить координаты адресов — Geoapify
echo    A  Обработать очередь описаний через Qwen
echo.
echo    0  Выход
echo.
choice /c 0123456789ABGLMRSC /n /m "Выберите пункт: "
if errorlevel 255 goto exit
if errorlevel 18 goto cian_service_login
if errorlevel 17 goto service_help
if errorlevel 16 goto refresh_ru09_media
if errorlevel 15 goto normalize_media
if errorlevel 14 goto show_logs
if errorlevel 13 goto geocode_addresses
if errorlevel 12 goto backup_database
if errorlevel 11 goto ai_only
if errorlevel 10 goto recreate
if errorlevel 9 goto summary
if errorlevel 8 goto init
if errorlevel 7 goto export_database
if errorlevel 6 goto trial
if errorlevel 5 goto check_menu
if errorlevel 4 goto collect_all
if errorlevel 3 goto screenshots_from_db
if errorlevel 2 goto collect
goto exit

:cian_service_login
call "Вход в Циан для службы.bat" --menu
goto result

:service_help
start "" notepad.exe "%~dp0docs\windows-service.md"
goto menu

:show_logs
if not exist "logs" mkdir "logs"
start "" explorer.exe "%~dp0logs"
goto menu

:check_menu
"%PY%" -u scripts\check_full.py
goto result

:check_cli
"%PY%" -u scripts\check_full.py
set "RC=%ERRORLEVEL%"
popd
exit /b %RC%

:trial
echo Проба обращается к сайтам. Используется сохранённый профиль Циана.
call :run_collect --full --pages 1 --limit 1 --no-db --media-dir exports\trial\media --export trial\sample --cian-audit exports\trial\cian-fields.json
goto result

:ai_only
call :run_collect --ai-only --ai-debug
goto result

:screenshots_from_db
"%PY%" -u -m rema_parser --screenshots-from-db
goto result

:normalize_media
"%PY%" -u scripts\normalize_media.py --apply
goto result

:refresh_ru09_media
call :run_collect --source ru09 --media --refresh-media --no-enrich-descriptions --threads 3 --no-removal-check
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
echo    4  Полный сбор всех площадок с медиа — как пункт 3 главного меню
echo    5  Циан и Авито вместе
echo    6  ru09 и Циан вместе, с медиа ru09
echo    0  Назад
echo.
choice /c 0123456 /n /m "Выбери источник: "
if errorlevel 255 goto menu
if errorlevel 7 goto collect_ru09_cian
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
echo Циан использует cookies из config\cian-browser-cookies.json или .txt и сохранённую сессию.
echo Если вход не подтверждён, войдите в Chromium. Ожидание входа — до 10 минут.
echo Сохраняются печатный снимок и до 10 фотографий каждого объявления.
echo Откроется Chromium. Поворотная CAPTCHA проверяется локальной моделью.
echo Если модель сомневается, пройдите проверку вручную в этом окне.
call :run_collect --source cian --cian-login --cian-local-captcha
goto result

:collect_pair
call :run_collect --source cian-avito --avito-browser --cian-login
goto result

:collect_ru09_cian
echo Снимки ru09 создаются внутри Chromium, открытый RDP не требуется.
echo Циан использует cookies из config\cian-browser-cookies.json или .txt и сохранённую сессию.
echo Если вход не подтверждён, войдите в Chromium. При необходимости пройдите CAPTCHA.
echo Для Циана сохраняются печатный снимок и до 10 фотографий каждого объявления.
call :run_collect --source ru09-cian --cian-login --cian-local-captcha --media
goto result

:collect_all
echo Продажа и аренда, коммерческая недвижимость и земля. Все страницы.
echo Для Циана нужен подтверждённый вход. При запросе войдите в Chromium.
call :run_collect --full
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
set "RC=%ERRORLEVEL%"
if "%RC%"=="0" (echo Готово.) else (echo Код завершения %RC%. Подробности выше.)
echo.
pause
goto menu

:exit
popd
exit /b 0

:failed_config
echo Не удалось загрузить конфигурацию REMA.
popd
exit /b 1

:run_collect
setlocal
set "REMA_AUTO_LOG=1"
set "REMA_PAGES=%PAGES%"
if not defined REMA_ENRICH_DURING_COLLECT set "REMA_ENRICH_DURING_COLLECT=1"
"%PY%" -u -m rema_parser %*
endlocal & set "RC=%ERRORLEVEL%"
if defined REMA_COLLECT_FROM_COMMAND_LINE popd
exit /b %RC%
