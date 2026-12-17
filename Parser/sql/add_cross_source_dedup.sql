-- Reversible links only: original offers, profiles and price histories stay intact.
ALTER TABLE market_supply
    ADD COLUMN IF NOT EXISTS dedup_group_id BIGINT REFERENCES market_supply(id_supply) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS dedup_reason TEXT;
CREATE INDEX IF NOT EXISTS market_supply_dedup_group_idx ON market_supply(dedup_group_id)
    WHERE dedup_group_id IS NOT NULL;
