-- Временные таблицы заполнены проверенными значениями внутри транзакции.
INSERT INTO region (name)
SELECT DISTINCT region FROM geo_fix
ON CONFLICT (name) DO NOTHING;

INSERT INTO district_or_okrug (id_region, name)
SELECT DISTINCT r.id_region, f.district FROM geo_fix f JOIN region r ON r.name = f.region
ON CONFLICT (id_region, name) DO NOTHING;

INSERT INTO settlement (id_district_or_okrug, name)
SELECT DISTINCT d.id_district_or_okrug, f.settlement
FROM geo_fix f JOIN region r ON r.name = f.region
JOIN district_or_okrug d ON (d.id_region, d.name) = (r.id_region, f.district)
ON CONFLICT (id_district_or_okrug, name) DO NOTHING;

UPDATE address a
SET id_settlement = s.id_settlement, street = f.street, house_number = f.house,
    microdistrict_or_zone = f.zone
FROM geo_fix f JOIN region r ON r.name = f.region
JOIN district_or_okrug d ON (d.id_region, d.name) = (r.id_region, f.district)
JOIN settlement s ON (s.id_district_or_okrug, s.name) = (d.id_district_or_okrug, f.settlement)
WHERE a.id_address = f.id_address;

INSERT INTO wall_material (name)
SELECT DISTINCT f.target FROM material_fix f
WHERE f.target IS NOT NULL AND NOT EXISTS (SELECT FROM wall_material w WHERE w.name = f.target);

UPDATE spec_building b SET id_material = (SELECT min(w.id_material) FROM wall_material w WHERE w.name=f.target)
FROM material_fix f WHERE b.id_material = f.id_material;

DELETE FROM wall_material w USING material_fix f
WHERE w.id_material = f.id_material
AND NOT EXISTS (SELECT FROM spec_building b WHERE b.id_material = w.id_material);

