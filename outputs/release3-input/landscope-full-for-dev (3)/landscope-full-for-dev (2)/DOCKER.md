# LandScope local Docker environment

## Запуск этой копии проекта на Windows

Откройте Docker Desktop и дождитесь состояния **Engine running**, затем запустите
`ЗАПУСТИТЬ-DOCKER.cmd` из этой папки. Скрипт запросит адрес PostgreSQL, имя базы,
пользователя и пароль и поднимет `docker-compose.local.yml`. Сайт этой копии
откроется на <http://localhost:8081/>; порт 8080 остаётся за прежней копией.
Пароль не записывается в файлы проекта.

Для диагностики после запуска:

```powershell
docker compose -f docker-compose.local.yml ps
docker compose -f docker-compose.local.yml logs --tail=100 backend
```

Тесты с регистрацией и заказами запускайте только на отдельной тестовой базе:
они создают и удаляют данные.

Стек: `postgis/postgis:16-3.4` + FastAPI (Python 3.12) + `nginx:alpine`.
Фронтенд и медиа подключаются только через `volumes` из соседних папок, исходники не копируются.

## Запуск и остановка

Перед запуском локального сайта `start-local.ps1` копирует единый справочник из
`Parser/rema_parser/property_types.json` в `frontend/data/property_types.json`.
Если фронтенд публикуется в отдельную папку, перед публикацией выполните:

```powershell
.\sync-property-types.ps1 -Destination 'ПУТЬ_К_ПУБЛИКУЕМОМУ_ФРОНТЕНДУ'
```

После изменения справочника повторите эту команду и обновите страницу каталога.

```cmd
docker compose up -d --build
docker compose ps
docker compose logs -f backend
```

Остановка:

```cmd
docker compose down
```

## Проверка

- Фронтенд: <http://localhost/>
- Health (реальный `SELECT 1` + количество строк в `market_supply`): <http://localhost/api/health>
- Swagger: <http://localhost/docs>

```cmd
curl.exe http://localhost/api/health
curl.exe "http://localhost/api/report/total-count?section=land"
curl.exe "http://localhost/api/report/total-count?section=commercial"
```

Ожидаемый ответ `total-count` — `{"total":1}` на демо-данных из `docker/db-init/02-demo.sql`.

## Заливка реального бэкапа в `db`

Бэкапы лежат в `..\REMA\REMA\Parser\backup\`. Они сняты клиентом PostgreSQL 18, поэтому `pg_restore`/`psql` версии 16 из контейнера `db` их не читают. Используйте одноразовый клиент `postgres:18` в сети проекта.

Для `.dump` (custom format):

```cmd
docker compose stop backend
docker compose exec -T db psql -U postgres -d postgres -c "DROP DATABASE IF EXISTS land_plots_db WITH (FORCE);"
docker compose exec -T db psql -U postgres -d postgres -c "CREATE DATABASE land_plots_db;"
docker run --rm -i --network landscope-backend_default -e PGPASSWORD=landscope_local_pass postgres:18 pg_restore -h db -U postgres -d land_plots_db --no-owner --no-privileges --clean --if-exists < "..\REMA\REMA\Parser\backup\rema_2026-11-23_18-53-45_690082.dump"
docker compose start backend
```

Дамп снят на PostgreSQL 18, а сервер в compose — 16, поэтому `pg_restore` может вывести
`unrecognized configuration parameter "transaction_timeout"` и вернуть код 1. Это ожидаемо:
таблицы и данные восстанавливаются. Проверьте результат через `/api/health`.

Для `.sql` (например, `current_schema.sql` — только схема, без данных):

```cmd
docker compose stop backend
docker compose exec -T db psql -U postgres -d postgres -c "DROP DATABASE IF EXISTS land_plots_db WITH (FORCE);"
docker compose exec -T db psql -U postgres -d postgres -c "CREATE DATABASE land_plots_db;"
docker run --rm -i --network landscope-backend_default -e PGPASSWORD=landscope_local_pass postgres:18 psql -h db -U postgres -d land_plots_db -v ON_ERROR_STOP=1 < "..\REMA\REMA\Parser\backup\current_schema.sql"
docker compose start backend
```

После восстановления проверьте `http://localhost/api/health` и `http://localhost/api/report/total-count`.

## Пересоздание локальной БД

Удаляет volume `pgdata` и заново выполняет `01-schema.sql` + `02-demo.sql`:

```cmd
docker compose down -v
docker compose up -d --build
```

## Переменные окружения

Значения берутся из `.env` (шаблон — `.env.example`):

| Переменная | Назначение |
| --- | --- |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | учётные данные локальной БД |
| `APP_PORT` | внешний порт nginx (по умолчанию 80) |
| `FRONTEND_DIR` | `..\LandScope-Windows\LandScope-Windows\wwwroot` |
| `MEDIA_DIR` | `..\REMA\REMA\Parser\media` |
