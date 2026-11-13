-- Переименование типа в существующей БД с сохранением id_type.
UPDATE object_type AS t
SET name = 'Нежилое'
FROM object_view AS v
WHERE v.id_view = t.id_view
  AND lower(v.name) = 'коммерческая'
  AND lower(t.name) IN ('свободное назначение', 'свободного назначения');
