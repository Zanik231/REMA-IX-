CREATE TABLE IF NOT EXISTS plans (
    id SERIAL PRIMARY KEY,
    code TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    price_rub INTEGER NOT NULL,
    duration_days INTEGER,
    max_users INTEGER,
    max_devices_per_user INTEGER NOT NULL DEFAULT 2,
    exports_quota INTEGER,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

INSERT INTO plans (code, name, price_rub, duration_days, max_users, max_devices_per_user, exports_quota)
VALUES
    ('demo', 'Демо-доступ (5 выгрузок)', 0, NULL, 1, 2, 5),
    ('single_export', 'Разовая выгрузка', 490, NULL, 1, 2, 1),
    ('solo', '1 пользователь (1 месяц)', 4990, 30, 1, 2, NULL),
    ('team_3', 'До 3 пользователей (1 месяц)', 6990, 30, 3, 2, NULL),
    ('unlimited', 'Безлимит пользователей (1 месяц)', 11990, 30, NULL, 2, NULL)
ON CONFLICT (code) DO UPDATE SET
    name = EXCLUDED.name,
    price_rub = EXCLUDED.price_rub,
    duration_days = EXCLUDED.duration_days,
    max_users = EXCLUDED.max_users,
    max_devices_per_user = EXCLUDED.max_devices_per_user,
    exports_quota = EXCLUDED.exports_quota,
    is_active = TRUE;

CREATE TABLE IF NOT EXISTS users (
    id BIGSERIAL PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    full_name TEXT,
    role TEXT NOT NULL DEFAULT 'user',
    email_verified BOOLEAN NOT NULL DEFAULT FALSE,
    demo_exports_left INTEGER NOT NULL DEFAULT 5,
    paid_exports_left INTEGER NOT NULL DEFAULT 0,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS organizations (
    id BIGSERIAL PRIMARY KEY,
    name TEXT NOT NULL,
    owner_user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS organization_members (
    id BIGSERIAL PRIMARY KEY,
    organization_id BIGINT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role TEXT NOT NULL DEFAULT 'member',
    status TEXT NOT NULL DEFAULT 'active',
    joined_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (organization_id, user_id)
);

CREATE TABLE IF NOT EXISTS subscriptions (
    id BIGSERIAL PRIMARY KEY,
    organization_id BIGINT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    plan_id INTEGER NOT NULL REFERENCES plans(id),
    status TEXT NOT NULL DEFAULT 'pending',
    starts_at TIMESTAMPTZ,
    ends_at TIMESTAMPTZ,
    created_by_user_id BIGINT REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS payment_orders (
    id BIGSERIAL PRIMARY KEY,
    order_uid TEXT UNIQUE NOT NULL,
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    organization_id BIGINT REFERENCES organizations(id) ON DELETE SET NULL,
    plan_id INTEGER NOT NULL REFERENCES plans(id),
    amount_rub INTEGER NOT NULL,
    payment_method TEXT NOT NULL DEFAULT 'sbp_qr',
    payment_code TEXT UNIQUE NOT NULL,
    qr_payload TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    user_marked_paid_at TIMESTAMPTZ,
    confirmed_at TIMESTAMPTZ,
    confirmed_by TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS user_devices (
    id BIGSERIAL PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    device_name TEXT NOT NULL,
    device_key_hash TEXT NOT NULL,
    user_agent TEXT,
    last_ip TEXT,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    last_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    revoked_at TIMESTAMPTZ
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_user_devices_active_key_hash
    ON user_devices (device_key_hash)
    WHERE is_active = TRUE;

CREATE INDEX IF NOT EXISTS idx_user_devices_user_active
    ON user_devices (user_id, is_active);

CREATE TABLE IF NOT EXISTS auth_links (
    id BIGSERIAL PRIMARY KEY,
    user_id BIGINT REFERENCES users(id) ON DELETE CASCADE,
    email TEXT NOT NULL,
    purpose TEXT NOT NULL,
    token_hash TEXT UNIQUE NOT NULL,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    expires_at TIMESTAMPTZ NOT NULL,
    used_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_auth_links_email_purpose_created
    ON auth_links (LOWER(email), purpose, created_at DESC);

CREATE TABLE IF NOT EXISTS export_logs (
    id BIGSERIAL PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    organization_id BIGINT REFERENCES organizations(id) ON DELETE SET NULL,
    device_id BIGINT REFERENCES user_devices(id) ON DELETE SET NULL,
    export_type TEXT NOT NULL,
    rows_count INTEGER NOT NULL DEFAULT 0,
    charge_source TEXT NOT NULL,
    filters_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);