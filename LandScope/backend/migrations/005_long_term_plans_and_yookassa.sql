INSERT INTO plans (code, name, price_rub, duration_days, max_users, max_devices_per_user, exports_quota)
VALUES
    ('solo_6m', '1 пользователь (6 месяцев, -12%)', 26490, 180, 1, 2, NULL),
    ('solo_12m', '1 пользователь (1 год, -25%)', 44900, 365, 1, 2, NULL),
    ('team_3_6m', 'До 3 пользователей / 6 устройств (6 месяцев, -12%)', 36900, 180, 3, 2, NULL),
    ('team_3_12m', 'До 3 пользователей / 6 устройств (1 год, -25%)', 62900, 365, 3, 2, NULL),
    ('unlimited_6m', 'Безлимит пользователей (6 месяцев, -12%)', 63900, 180, NULL, 2, NULL),
    ('unlimited_12m', 'Безлимит пользователей (1 год, -25%)', 107900, 365, NULL, 2, NULL)
ON CONFLICT (code) DO UPDATE SET
    name = EXCLUDED.name,
    price_rub = EXCLUDED.price_rub,
    duration_days = EXCLUDED.duration_days,
    max_users = EXCLUDED.max_users,
    max_devices_per_user = EXCLUDED.max_devices_per_user,
    exports_quota = EXCLUDED.exports_quota,
    is_active = TRUE;

ALTER TABLE payment_orders ADD COLUMN IF NOT EXISTS external_payment_id TEXT;
CREATE INDEX IF NOT EXISTS idx_payment_orders_external_id ON payment_orders (external_payment_id) WHERE external_payment_id IS NOT NULL;