@echo off
chcp 65001 >nul
setlocal
pushd "%~dp0"
if errorlevel 1 exit /b 1
echo Сбор ru09 и Циана: продажа и аренда, коммерческая недвижимость и земля.
echo Данные сохраняются в БД из config\rema_config.bat. Фото и скриншоты ru09 включены.
echo НДС собирается автоматически. Отчёты НДС по площадкам сохраняются рядом с журналом в logs.
echo Снимки ru09 создаются внутри Chromium, без зависимости от открытого RDP.
echo Циан использует cookies из config\cian-browser-cookies.json или .txt и сохранённую сессию.
echo Если вход не подтверждён, войдите в свой аккаунт в открывшемся Chromium.
echo Для каждого объявления Циана сохраняются печатный снимок и до 10 фотографий.
echo При необходимости пройдите CAPTCHA в этом окне.
echo Ожидание ручной проверки — до 10 минут. Подробный ход сбора — в журнале logs.
echo Для остановки сбора нажмите Ctrl+C.
echo.
call rema.bat --source ru09-cian --cian-login --cian-local-captcha --media %*
set "COLLECT_RC=%ERRORLEVEL%"
echo.
echo Сбор завершён. Код возврата: %COLLECT_RC%. Итог по каждому источнику указан выше.
if "%~1"=="" pause
popd & exit /b %COLLECT_RC%
