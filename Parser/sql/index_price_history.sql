-- Для существующей базы. Запускать отдельной командой вне транзакции.
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_price_history_supply_date
    ON price_history (id_supply, date_recording DESC NULLS LAST, id_history DESC);
