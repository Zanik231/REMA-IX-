-- Apply once to an existing REMA schema in a transaction. Raw history stays intact.
CREATE TABLE IF NOT EXISTS listing_price_review (
    id_history bigint PRIMARY KEY REFERENCES price_history(id_history) ON DELETE CASCADE,
    price_status text NOT NULL CHECK (price_status IN
        ('auction_start', 'negotiable', 'on_request', 'unverified', 'confirmed')),
    evidence text NOT NULL CHECK (btrim(evidence) <> ''),
    reviewed_at timestamptz NOT NULL DEFAULT current_timestamp
);

-- A review concerns one observed quote, never the listing's subsequent prices.
CREATE OR REPLACE VIEW reviewed_price_history AS
SELECT id_history, id_supply, date_recording, price_basis, rent_period,
       CASE WHEN price_status IN ('listed','confirmed') THEN price_amount END AS price_amount,
       CASE WHEN price_status IN ('listed','confirmed') THEN source_price_per_m2 END AS source_price_per_m2,
       CASE WHEN price_status IN ('listed','confirmed') THEN source_price_per_m2_rent_period END
           AS source_price_per_m2_rent_period,
       price_amount AS original_price_amount, price_status,
       CASE WHEN price_status = 'auction_start' THEN price_amount END AS auction_start_price,
       evidence AS price_evidence
FROM (
    SELECT h.*, r.evidence,
           CASE WHEN h.price_amount = 1 THEN coalesce(r.price_status, 'unverified')
                ELSE 'listed' END AS price_status
    FROM price_history h
    LEFT JOIN listing_price_review r ON r.id_history=h.id_history AND h.price_amount=1
) classified;

-- Keep the latest observation even when its market amount is unknown.
CREATE OR REPLACE VIEW current_listing_prices AS
SELECT m.id_supply, h.id_history, h.date_recording, h.price_basis, h.rent_period,
       h.price_amount, h.source_price_per_m2, h.source_price_per_m2_rent_period,
       h.original_price_amount, coalesce(h.price_status,'missing') AS price_status,
       h.auction_start_price, h.price_evidence
FROM market_supply m
LEFT JOIN LATERAL (
    SELECT * FROM reviewed_price_history x WHERE x.id_supply=m.id_supply
    ORDER BY date_recording DESC NULLS LAST, id_history DESC LIMIT 1
) h ON TRUE;
