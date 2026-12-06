-- Synthetic data for the payments database: one charge for every seeded order
-- that tried to pay (about 6.4 million), so the two databases agree: same
-- order, amount and merchant, approved for paid orders and declined for failed
-- ones, a few seconds after the order was placed.
-- The card numbers are made-up digits, one per customer, not real cards. They
-- are here so that the investigator's redaction can be tested against card-like data.
-- Run with: make seed, which first copies the orders across into seed_orders
-- (the two databases can't read each other: one login each).

BEGIN;

-- Stop if the copy brought nothing: a failed copy must not leave payments empty
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM seed_orders) THEN
        RAISE EXCEPTION 'seed_orders is empty: the copy from the orders database failed';
    END IF;
END $$;

TRUNCATE charges RESTART IDENTITY;

SELECT setseed(0.42);

INSERT INTO charges (order_id, amount_paise, card_number, merchant_id, status, bank_reference, created_at)
SELECT o.order_id,
       o.amount_paise,
       -- 15 hex digits of a hash of the email, letters mapped to digits: the
       -- same card for every order of the same customer
       '4' || translate(substr(md5(o.customer_email), 1, 15), 'abcdef', '012345'),
       o.merchant_id,
       CASE WHEN o.status = 'paid' THEN 'approved' ELSE 'declined' END,
       'BNK-' || upper(substr(md5(o.order_id::text), 1, 12)),
       o.created_at + (1 + random() * 4) * interval '1 second'
FROM seed_orders AS o
ORDER BY o.order_id;

DROP TABLE seed_orders;

COMMIT;

ANALYZE charges;
