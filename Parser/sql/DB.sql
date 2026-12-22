BEGIN;

-- ==========================================================
-- 1. ОЧИСТКА БАЗЫ ДАННЫХ (для безопасного перезапуска)
-- ==========================================================
DROP TABLE IF EXISTS listing_decision;
DROP TABLE IF EXISTS profile_cadastre_pin CASCADE;
DROP TABLE IF EXISTS listing_priority;
DROP TABLE IF EXISTS listing_vision;
DROP TABLE IF EXISTS description_ai_cache;
DROP TABLE IF EXISTS listing_change;
DROP TABLE IF EXISTS listing_diagnostic;
DROP TABLE IF EXISTS listing_repost;
DROP TABLE IF EXISTS description_ai_job;
DROP TABLE IF EXISTS spec_market_deal CASCADE;
DROP TABLE IF EXISTS spec_building CASCADE;
DROP TABLE IF EXISTS spec_land CASCADE;
DROP TABLE IF EXISTS listing_price_review CASCADE;
DROP TABLE IF EXISTS price_history CASCADE;
DROP TABLE IF EXISTS object_rooms CASCADE;
DROP TABLE IF EXISTS market_supply CASCADE;
DROP TABLE IF EXISTS seller_profile CASCADE;
DROP TABLE IF EXISTS object_profile CASCADE;
DROP TABLE IF EXISTS address CASCADE;
-- Удаление справочника предыдущей версии схемы.
DROP TABLE IF EXISTS city CASCADE;
DROP TABLE IF EXISTS settlement CASCADE;
DROP TABLE IF EXISTS district_or_okrug CASCADE;
DROP TABLE IF EXISTS region CASCADE;
DROP TABLE IF EXISTS source_platform CASCADE;
DROP TABLE IF EXISTS type_seller CASCADE;
DROP TABLE IF EXISTS renovation_types CASCADE;
DROP TABLE IF EXISTS deal_types CASCADE;
DROP TABLE IF EXISTS land_vri_types CASCADE;
DROP TABLE IF EXISTS wall_material CASCADE;
DROP TABLE IF EXISTS room_type CASCADE;
DROP TABLE IF EXISTS object_type CASCADE;
DROP TABLE IF EXISTS object_view CASCADE;


-- ==========================================================
-- 2. СОЗДАНИЕ ТАБЛИЦ (DDL)
-- ==========================================================

-- 1. Виды недвижимости
CREATE TABLE object_view (
    id_view SERIAL PRIMARY KEY,
    name VARCHAR(100) NOT NULL
);

-- 2. Иерархические типы объектов
CREATE TABLE object_type (
    id_type SERIAL PRIMARY KEY,
    id_view INT NOT NULL REFERENCES object_view(id_view),
    name VARCHAR(100) NOT NULL
);

-- 3. Назначение помещений
CREATE TABLE room_type (
    id_room_type SERIAL PRIMARY KEY,
    name VARCHAR(100) NOT NULL
);

-- 4. Materials наружных стен
CREATE TABLE wall_material (
    id_material SERIAL PRIMARY KEY,
    name VARCHAR(100) NOT NULL
);

-- 5. Справочник ВРИ по документам Росреестра
CREATE TABLE land_vri_types (
    id_vri SERIAL PRIMARY KEY,
    name VARCHAR(150) NOT NULL
);

-- 6. Условия, формы и юридические виды сделок
CREATE TABLE deal_types (
    id_deal_type SERIAL PRIMARY KEY,
    name VARCHAR(100) NOT NULL
);

-- 7. Виды внутренней отделки
CREATE TABLE renovation_types (
    id_renovation SERIAL PRIMARY KEY,
    name VARCHAR(100) NOT NULL
);

-- 8. Типы контрагентов
CREATE TABLE type_seller (
    id_type_seller SERIAL PRIMARY KEY,
    name VARCHAR(100) NOT NULL
);

-- 9. Платформы парсинга
CREATE TABLE source_platform (
    id_source SERIAL PRIMARY KEY,
    name VARCHAR(50) NOT NULL
);

-- ==========================================================
-- ИЕРАРХИЧЕСКАЯ ГЕОГРАФИЧЕСКАЯ СТРУКТУРА (Исправлено)
-- ==========================================================

-- 10.1. Регионы (Субъекты РФ)
CREATE TABLE region (
    id_region SERIAL PRIMARY KEY,
    name VARCHAR(150) NOT NULL UNIQUE
);

-- 10.2. Муниципальные районы или Городские округа
CREATE TABLE district_or_okrug (
    id_district_or_okrug SERIAL PRIMARY KEY,
    id_region INT NOT NULL REFERENCES region(id_region) ON DELETE CASCADE,
    name VARCHAR(150) NOT NULL,
    UNIQUE (id_region, name)
);

-- 10.3. Населенные пункты (Города, села, деревни, поселки)
CREATE TABLE settlement (
    id_settlement SERIAL PRIMARY KEY,
    id_district_or_okrug INT NOT NULL REFERENCES district_or_okrug(id_district_or_okrug) ON DELETE CASCADE,
    name VARCHAR(150) NOT NULL,
    UNIQUE (id_district_or_okrug, name)
);

-- 11. Физические адреса (Связаны со строгой географией)
CREATE TABLE address (
    id_address BIGSERIAL PRIMARY KEY,
    id_settlement INT NOT NULL REFERENCES settlement(id_settlement),
    microdistrict_or_zone VARCHAR(150) DEFAULT NULL, -- Название ЖК, СНТ, микрорайона или Промзоны
    street VARCHAR(255),
    house_number VARCHAR(30) DEFAULT NULL,
    latitude NUMERIC(9,6) DEFAULT NULL CHECK (latitude BETWEEN -90 AND 90),
    longitude NUMERIC(9,6) DEFAULT NULL CHECK (longitude BETWEEN -180 AND 180),
    CONSTRAINT address_coordinates_pair CHECK ((latitude IS NULL) = (longitude IS NULL))
);

ALTER TABLE address
    ADD COLUMN geocode_query TEXT,
    ADD COLUMN geocode_status TEXT CHECK (geocode_status IN ('confirmed', 'review', 'not_found')),
    ADD COLUMN geocode_result JSONB,
    ADD COLUMN geocoded_at TIMESTAMPTZ;

-- 12. Главные паспорта физических объектов
CREATE TABLE object_profile (
    id_profile BIGSERIAL PRIMARY KEY,
    id_type INT NOT NULL REFERENCES object_type(id_type),
    id_address BIGINT NOT NULL REFERENCES address(id_address),
    cadastral_number VARCHAR(50) DEFAULT NULL,
    latitude NUMERIC(9,6) DEFAULT NULL,
    longitude NUMERIC(9,6) DEFAULT NULL,
    total_area NUMERIC(12,2) NOT NULL,
    object_form TEXT CHECK (object_form IN ('building', 'premises')),
    has_separate_entrance BOOLEAN DEFAULT NULL,
    ceiling_height NUMERIC(4,2) DEFAULT NULL
);

-- 13. Карточки продавцов
CREATE TABLE seller_profile (
    id_seller BIGSERIAL PRIMARY KEY,
    name VARCHAR(255) DEFAULT NULL,
    id_type_seller INT NOT NULL REFERENCES type_seller(id_type_seller)
);

-- 14. Коммерческие объявления
CREATE TABLE market_supply (
    id_supply BIGSERIAL PRIMARY KEY,
    id_profile BIGINT NOT NULL REFERENCES object_profile(id_profile) ON DELETE CASCADE,
    id_source INT NOT NULL REFERENCES source_platform(id_source),
    external_obj_id VARCHAR(100) NOT NULL,
    operation_kind TEXT CHECK (operation_kind IN ('sale', 'rent')), -- Продажа / Аренда
    title TEXT DEFAULT NULL,
    description_text TEXT DEFAULT NULL,
    link_url TEXT NOT NULL,
    id_seller BIGINT REFERENCES seller_profile(id_seller) ON DELETE SET NULL,
    date_publication TIMESTAMPTZ DEFAULT NULL,
    date_first TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    date_last TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    delisted_at TIMESTAMPTZ DEFAULT NULL,
    exposure_months NUMERIC(4,1) DEFAULT NULL,
    verification_status VARCHAR(50) NOT NULL DEFAULT 'not_verified',
    source_area_unit VARCHAR(20) NOT NULL DEFAULT 'sq_m',
    floor_number INT DEFAULT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    UNIQUE (id_source, external_obj_id)
);

-- Межплощадочные связи без удаления исходных карточек.
ALTER TABLE market_supply
    ADD COLUMN dedup_group_id BIGINT REFERENCES market_supply(id_supply) ON DELETE SET NULL,
    ADD COLUMN dedup_reason TEXT;
CREATE INDEX market_supply_dedup_group_idx ON market_supply(dedup_group_id)
    WHERE dedup_group_id IS NOT NULL;

-- 15. Внутренние помещения и покомнатные площади
CREATE TABLE object_rooms (
    id_room BIGSERIAL PRIMARY KEY,
    id_profile BIGINT NOT NULL REFERENCES object_profile(id_profile) ON DELETE CASCADE,
    id_room_type INT NOT NULL REFERENCES room_type(id_room_type),
    area NUMERIC(6,2) NOT NULL,
    floor_number INT NOT NULL DEFAULT 1
);

-- 16. Хронологическая история цен
CREATE TABLE price_history (
    id_history BIGSERIAL PRIMARY KEY,
    id_supply BIGINT NOT NULL REFERENCES market_supply(id_supply) ON DELETE CASCADE,
    date_recording TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    price_basis TEXT CHECK (price_basis IN ('total', 'per_sqm')),
    rent_period TEXT CHECK (rent_period IN ('month', 'year')),
    price_amount NUMERIC(15,2) NOT NULL,
    source_price_per_m2 NUMERIC(15,2) CHECK (source_price_per_m2 >= 0),
    source_price_per_m2_rent_period TEXT CHECK (source_price_per_m2_rent_period IN ('month', 'year'))
);

CREATE INDEX idx_price_history_supply_date
    ON price_history (id_supply, date_recording DESC NULLS LAST, id_history DESC);

-- 17. Тех-характеристики земельных участков
CREATE TABLE spec_land (
    id_land BIGSERIAL PRIMARY KEY,
    id_profile BIGINT NOT NULL CONSTRAINT spec_land_profile_unique UNIQUE REFERENCES object_profile(id_profile) ON DELETE CASCADE,
    id_vri INT DEFAULT NULL REFERENCES land_vri_types(id_vri),
    is_fenced BOOLEAN NOT NULL DEFAULT FALSE,
    road_access VARCHAR(150) DEFAULT NULL,
    communication_package TEXT DEFAULT NULL,
    relief_shape VARCHAR(150) DEFAULT NULL
);

-- 18. Параметры капитальных строений
CREATE TABLE spec_building (
    id_building BIGSERIAL PRIMARY KEY,
    id_profile BIGINT NOT NULL CONSTRAINT spec_building_profile_unique UNIQUE REFERENCES object_profile(id_profile) ON DELETE CASCADE,
    id_material INT DEFAULT NULL REFERENCES wall_material(id_material),
    building_year INT DEFAULT NULL,
    power_kwt INT DEFAULT NULL,
    engineering_infrastructure TEXT DEFAULT NULL,
    is_has_security BOOLEAN NOT NULL DEFAULT FALSE,
    floor_load NUMERIC(5,2) DEFAULT NULL,
    logistics_markers TEXT DEFAULT NULL,
    total_floors INT DEFAULT NULL
);

-- 19. Финансовые и юридические условия рынка
CREATE TABLE spec_market_deal (
    id_market_deal BIGSERIAL PRIMARY KEY,
    id_supply BIGINT NOT NULL CONSTRAINT spec_market_deal_supply_unique UNIQUE REFERENCES market_supply(id_supply) ON DELETE CASCADE,
    id_deal_type INT NOT NULL REFERENCES deal_types(id_deal_type),
    id_renovation INT DEFAULT NULL REFERENCES renovation_types(id_renovation),
    has_nds BOOLEAN DEFAULT NULL,
    is_gab BOOLEAN DEFAULT NULL,
    monthly_income NUMERIC(15,2) DEFAULT NULL,
    renovation_state TEXT DEFAULT NULL,
    renovation_state_raw TEXT DEFAULT NULL,
    encumbrances_legal TEXT DEFAULT NULL
);

COMMENT ON COLUMN spec_market_deal.has_nds IS 'TRUE - цена с НДС, FALSE - без НДС, NULL - в объявлении не указано';

-- 20. Очередь обработки описаний через Qwen
CREATE TABLE description_ai_job (
    id_supply BIGINT PRIMARY KEY REFERENCES market_supply(id_supply) ON DELETE CASCADE,
    first_description TEXT,
    fields TEXT[] NOT NULL,
    completed_at TIMESTAMPTZ,
    retry_after TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    model TEXT,
    applied_values JSONB NOT NULL DEFAULT '{}'
);

CREATE INDEX description_ai_job_pending_idx
    ON description_ai_job (id_supply) WHERE completed_at IS NULL;

-- ==========================================================
-- 3. ЗАПОЛНЕНИЕ СТАТИЧЕСКИХ СПРАВОЧНИКОВ (DML)
-- ==========================================================

INSERT INTO object_view (name) VALUES ('Жилая'), ('Коммерческая'), ('Земля'), ('Сооружения');

INSERT INTO object_type (id_view, name) VALUES 
(1, 'Квартира'), (1, 'Коттедж'), (1, 'Дача'),
    (2, 'Офис'), (2, 'Склад'), (2, 'Производство'), (2, 'Торговля'), (2, 'Нежилое'), (2, 'Не указано'),
(3, 'СНТ'), (3, 'ИЖС'), (3, 'Сельхозпашня');

INSERT INTO room_type (name) VALUES ('Кухня'), ('Жилая комната'), ('Санузел'), ('Офисный кабинет'), ('Складская зона'), ('Офисы');
INSERT INTO wall_material (name) VALUES ('Железобетонные панели'), ('Кирпич'), ('Монолит-кирпич'), ('Профилированный брус'), ('Дерево (бревно)');
INSERT INTO land_vri_types (name) VALUES ('Ведение садоводства (СНТ)'), ('Сельскохозяйственное производство'), ('ИЖС'), ('СНТ / ДНП (Дачное строительство)');

-- ИСПРАВЛЕНО: Убраны синонимы ("Свободная" и "Прямая" схлопнуты), добавлены типы для аренды
INSERT INTO deal_types (name) VALUES 
('Не указано'), 
('Прямая продажа / Свободная продажа'), 
('Переуступка права'),
('Прямая аренда'),
('Субаренда');

INSERT INTO renovation_types (name) VALUES ('Обои/линолеум'), ('Штукатурка/покраска'), ('Вагонка'), ('Без отделки');
INSERT INTO type_seller (name) VALUES ('Собственник'), ('Агентство'), ('Застройщик'), ('Юр. лицо'), ('Частное лицо');
INSERT INTO source_platform (name) VALUES ('Авито'), ('Циан'), ('Ру09');

-- ==========================================================
-- ГЕОГРАФИЧЕСКОЕ НАПОЛНЕНИЕ ПИЛОТА (Исправлено)
-- ==========================================================

-- 1. Регион
INSERT INTO region (name) VALUES ('Томская область') RETURNING id_region; -- id = 1

-- 2. Районы и Округа (г. Томск отделен от Томского района!)
INSERT INTO district_or_okrug (id_region, name) VALUES 
(1, 'Не указан'), -- Томск без уточнения внутригородского района
(1, 'Томский район'), -- id = 2
(1, 'Шегарский район'); -- id = 3
-- 3. Населенные пункты (Строго привязаны к своим округам/районам)
INSERT INTO settlement (id_district_or_okrug, name) VALUES
(1, 'г.Томск'),         -- Район уточняется по адресу объекта
(2, 'д. Кандинка'),    -- Находится в Томском районе (id = 2)
(2, 'д. Кисловка'),   -- Находится в Томском районе (id = 3)
(3, 'с. Мельниково');   -- Находится в Шегарском районе (id = 4)

COMMIT;
