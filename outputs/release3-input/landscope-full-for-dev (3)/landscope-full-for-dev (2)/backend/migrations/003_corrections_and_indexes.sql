CREATE TABLE IF NOT EXISTS corrections (
    id TEXT PRIMARY KEY,
    listing_id TEXT NOT NULL,
    message TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    reviewed_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_corrections_created_at ON corrections (created_at DESC, id DESC);

CREATE INDEX IF NOT EXISTS idx_market_supply_op_active_date
    ON public.market_supply (operation_kind, is_active, date_publication DESC NULLS LAST, date_first DESC NULLS LAST, id_supply DESC);

CREATE INDEX IF NOT EXISTS idx_price_history_supply_date
    ON public.price_history (id_supply, date_recording DESC NULLS LAST, id_history DESC);

CREATE INDEX IF NOT EXISTS idx_spec_land_profile
    ON public.spec_land (id_profile, id_land DESC);

CREATE INDEX IF NOT EXISTS idx_spec_building_profile
    ON public.spec_building (id_profile, id_building DESC);

CREATE INDEX IF NOT EXISTS idx_spec_market_deal_supply
    ON public.spec_market_deal (id_supply, id_market_deal DESC);