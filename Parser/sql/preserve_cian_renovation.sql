-- Разрешает исходные формулировки Циана. Существующие значения не изменяются.
ALTER TABLE spec_market_deal
    DROP CONSTRAINT IF EXISTS spec_market_deal_renovation_state_check,
    ALTER COLUMN renovation_state TYPE TEXT;
