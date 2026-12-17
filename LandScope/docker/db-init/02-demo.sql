-- Только для пустой тестовой базы после DB.sql; не для рабочего сервера.
BEGIN;
-- ==========================================================
-- 4. ТЕСТОВЫЙ ПРИМЕР ЗАПОЛНЕНИЯ (Участок в д. Кандинка из Excel)
-- ==========================================================
-- Адрес: Томская обл -> Томский р-н -> д. Кандинка -> СНТ "Солнечный" -> ул. Новая
INSERT INTO address (id_settlement, microdistrict_or_zone, street, house_number)
VALUES (2, 'СНТ "Солнечный"', 'ул. Новая', NULL); -- Вернет id_address = 1
-- Паспорт объекта: Земля (id_type = 10 "СНТ"), площадь 26 000 кв.м (260 соток)
INSERT INTO object_profile (id_type, id_address, total_area, object_form)
VALUES (10, 1, 26000.00, 'premises'); -- Вернет id_profile = 1
-- Объявление: Авито, продажа, цена за объект целиком, единицы источника - сотки
INSERT INTO market_supply (id_profile, id_source, external_obj_id, operation_kind, title, link_url, id_seller, source_area_unit, is_active)
VALUES (1, 1, 'AV-EARTH-99', 'sale', 'Участок 260 сот.', 'avito.ru', NULL, 'sotka', TRUE); -- id_supply = 1
-- Спецификация земли
INSERT INTO spec_land (id_profile, id_vri, road_access, communication_package, relief_shape)
VALUES (1, 4, 'Грунтовая дорога', 'Электричество и газ по границе', 'Ровный, прямоугольный');
-- История цен (Текущая цена из выгрузки 500 000 руб)
INSERT INTO price_history (id_supply, price_basis, price_amount)
VALUES (1, 'total', 500000.00);
COMMIT;