-- Добавляет очередь обработки описаний без удаления существующих данных.
BEGIN;

-- Та же блокировка, что используется в description_ai.ensure_queue().
SELECT pg_advisory_xact_lock(184617556, 1);

CREATE TABLE IF NOT EXISTS description_ai_job (
    id_supply BIGINT PRIMARY KEY REFERENCES market_supply(id_supply) ON DELETE CASCADE,
    first_description TEXT,
    fields TEXT[] NOT NULL,
    completed_at TIMESTAMPTZ,
    retry_after TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    model TEXT,
    applied_values JSONB NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS description_ai_job_pending_idx
    ON description_ai_job (id_supply) WHERE completed_at IS NULL;

COMMIT;
