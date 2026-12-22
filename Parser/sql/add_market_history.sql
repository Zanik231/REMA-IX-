-- Добавочные таблицы. Исходные объявления и цены не изменяются.
CREATE TABLE IF NOT EXISTS listing_change (
    id_change BIGSERIAL PRIMARY KEY,
    id_supply BIGINT NOT NULL REFERENCES market_supply(id_supply) ON DELETE CASCADE,
    changed_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    kind TEXT NOT NULL CHECK (kind IN ('new','edit','removed','returned','qwen','conflict')),
    changes JSONB NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS listing_change_by_offer ON listing_change (id_supply, id_change DESC);
CREATE INDEX IF NOT EXISTS listing_change_by_day ON listing_change (changed_at);

CREATE TABLE IF NOT EXISTS listing_repost (
    id_supply BIGINT PRIMARY KEY REFERENCES market_supply(id_supply) ON DELETE CASCADE,
    previous_id BIGINT NOT NULL UNIQUE REFERENCES market_supply(id_supply) ON DELETE CASCADE,
    reason TEXT NOT NULL,
    CHECK (id_supply <> previous_id)
);

CREATE TABLE IF NOT EXISTS listing_diagnostic (
    id_supply BIGINT PRIMARY KEY REFERENCES market_supply(id_supply) ON DELETE CASCADE,
    price_state TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS listing_priority (
    id_supply BIGINT PRIMARY KEY REFERENCES market_supply(id_supply) ON DELETE CASCADE,
    reason TEXT NOT NULL,
    requested_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE IF NOT EXISTS listing_decision (
    id_decision BIGSERIAL PRIMARY KEY,
    id_supply BIGINT NOT NULL REFERENCES market_supply(id_supply) ON DELETE CASCADE,
    decided_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    operator_name TEXT NOT NULL DEFAULT session_user,
    revision TEXT NOT NULL,
    previous_id BIGINT REFERENCES listing_decision(id_decision),
    undo_of BIGINT REFERENCES listing_decision(id_decision),
    approved BOOLEAN NOT NULL,
    corrections JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS listing_decision_by_offer ON listing_decision(id_supply,id_decision DESC);
