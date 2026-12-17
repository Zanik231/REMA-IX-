-- Backfill records from the stored address, preserving newer parser evidence.
INSERT INTO listing_address_review(id_supply,status,reason,evidence,checked_address)
SELECT s.id_supply,'partial','Историческая запись, исходная карточка не проверена',
       jsonb_build_object('id_address',a.id_address,'origin','database'), jsonb_strip_nulls(jsonb_build_object(
       'settlement',nullif(st.name,'Не указан'),'region',nullif(r.name,'Не указан'),
       'district_or_okrug',nullif(d.name,'Не указан'),'microdistrict_or_zone',a.microdistrict_or_zone,
       'street',a.street,'house_number',a.house_number))
FROM market_supply s JOIN object_profile p USING(id_profile) JOIN address a USING(id_address)
JOIN settlement st USING(id_settlement) JOIN district_or_okrug d USING(id_district_or_okrug)
JOIN region r USING(id_region)
ON CONFLICT DO NOTHING;
