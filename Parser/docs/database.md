# Пересоздание базы для сервера

`DB.sql` перенесён в `sql/DB.sql`. Парсер теперь использует географические таблицы `region`, `district_or_okrug`, `settlement`; старые запросы сервера к `city` и `address.district` тоже необходимо обновить. Исходников сервера в этом проекте нет.

## Перед сбросом

Остановите приложение сервера и задание сбора. Укажите нужный сервер и базу в `config/rema_config.bat`. Команда `recreate` удаляет объявления, адреса, продавцов, характеристики и историю цен REMA, заново создаёт таблицы и справочники. Она не переносит старые данные. Сбрасываются также последовательности ID: внешние ссылки на старые ID перестанут соответствовать новым объектам.

Сделайте резервную копию **до** запуска схемы. В `rema.bat` выберите **B — Создать бэкап БД**. Меню берёт настройки подключения из `config/rema_config.bat` и сохраняет архив с датой и временем в папку `backup/` рядом с `rema.bat`. Для этого `pg_dump.exe` должен быть доступен в `PATH`.

Для ручного запуска подставьте реальные хост, пользователя и базу:

```powershell
pg_dump -h localhost -p 5432 -U postgres -d land_plots_db -Fc -f rema_before_reset.dump
if ($LASTEXITCODE -ne 0) { throw 'Резервная копия не создана' }
pg_restore --list rema_before_reset.dump
```

Утилиты находятся в `bin` установки PostgreSQL. Если их нет в PATH, используйте полный путь, например `& 'C:\Program Files\PostgreSQL\18\bin\pg_dump.exe' ...`. Пароль вводится по запросу клиента; не включайте его в команду. Проверка списка подтверждает чтение архива; надёжная проверка резервной копии — восстановление в отдельную тестовую БД.

## Вариант 1: скрипты проекта на Windows

В корне проекта:

```powershell
.\scripts\init.bat recreate
if ($LASTEXITCODE -ne 0) { throw 'Схема не загружена — не запускайте сбор' }
.\scripts\collect.bat
```

`init.bat` устанавливает Python-зависимости. `scripts/db_admin.py` подключается к служебной БД `postgres`, создаёт целевую БД при отсутствии и загружает `sql/DB.sql`. Для создания новой БД нужно право `CREATEDB`; для пересоздания существующих таблиц — права их владельца. Если служебная БД недоступна или нет права создавать базы, попросите администратора заранее создать базу и используйте вариант с `psql` ниже.

Без аргумента `recreate` существующие таблицы не меняются. При пустой базе схема загружается. Меню `rema.bat` использует те же настройки; устаревшая ссылка на `Qwen_sql_...sql` удалена.

## Вариант 2: напрямую через PostgreSQL

Для существующей базы (из корня проекта):

```powershell
psql -X -h localhost -p 5432 -U postgres -d land_plots_db -v ON_ERROR_STOP=1 -f sql/DB.sql
```

Для новой базы сначала создайте её:

```powershell
createdb -h localhost -p 5432 -U postgres -E UTF8 -T template0 land_plots_db
```

`sql/DB.sql` содержит `BEGIN` перед удалением таблиц и `COMMIT` после справочников. Если загрузка завершается ошибкой, изменения транзакции откатываются. Само создание новой базы не входит в эту транзакцию. В скрипте используются `DROP ... CASCADE`: связанные представления и внешние ключи сторонних таблиц могут удалиться, даже если эти таблицы не перечислены в скрипте. Права доступа, выданные на старые таблицы, нужно выдать заново после их пересоздания, если сервер подключается другой ролью.

Пример проверки после загрузки схемы:

```sql
SELECT count(*) FROM market_supply; -- 0 до первого сбора
SELECT r.name AS region, d.name AS district, s.name AS settlement
FROM settlement s
JOIN district_or_okrug d USING (id_district_or_okrug)
JOIN region r USING (id_region);
```

Тестовое объявление участка из исходного `DB.sql` перенесено в `sql/demo.sql`. Оно использует исходные ID справочников и пустой базы: не запускайте этот пример на рабочей или уже заполненной базе.

## Обновление сервера

Адрес объявления теперь выбирается так:

```sql
SELECT ms.external_obj_id, ms.title,
       r.name AS region, d.name AS district_or_okrug,
       s.name AS settlement, a.microdistrict_or_zone, a.street, a.house_number
FROM market_supply ms
JOIN object_profile op USING (id_profile)
JOIN address a USING (id_address)
JOIN settlement s USING (id_settlement)
JOIN district_or_okrug d USING (id_district_or_okrug)
JOIN region r USING (id_region);
```

После изменения серверных запросов и повторного сбора запустите приложение и восстановите расписание. В планировщике Windows обновите путь задания на `scripts\collect.bat`; рабочую папку можно указать корнем проекта.
