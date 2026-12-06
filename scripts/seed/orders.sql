-- Synthetic data for the orders database: 200 products and 8,000,000 orders,
-- a year of a mid-sized shop. Everything here is made up, but shaped like real
-- data, because the faults depend on its shape (PROJECT.md D57):
--   - Order IDs rise with time, as a real table's do: order 1 is a year old,
--     the last one a moment old.
--   - 1,000,000 customers. A few order often, most only now and then: about 8
--     orders each on average, the busiest about 200 a year.
--   - Popular products sell more than others; most orders are for one item.
--   - 75% paid, 5% payment failed (card declined), 20% pending: checkouts the
--     customer abandoned, which this shop never expires.
-- The same data on every run. Safe to run again: it empties the tables first.
-- Run with: make seed (a few minutes)

BEGIN;

TRUNCATE orders, products RESTART IDENTITY;

SELECT setseed(0.42);

-- 200 products from 50 merchants (four each), priced from Rs 49 to Rs 4,999
INSERT INTO products (name, price_paise, merchant_id)
SELECT 'Product ' || n,
       (4900 + floor(random() * 495000))::int,
       'MRC' || lpad((1 + n % 50)::text, 6, '0')
FROM generate_series(1, 200) AS n;

-- random() ^ k, with k above 1, piles values up near 0, so low-numbered
-- customers and products are picked more often than high-numbered ones.
-- ORDER BY n hands out the order IDs in time order.
INSERT INTO orders (customer_email, merchant_id, product_id, quantity, amount_paise, status, created_at)
SELECT 'user' || s.customer || '@example.com',
       p.merchant_id,
       p.id,
       s.quantity,
       p.price_paise * s.quantity,
       s.status,
       now() - interval '365 days' + (s.n / 8000000.0) * interval '365 days'
FROM (
    SELECT n,
           1 + floor(1000000 * random() ^ 1.3)::int AS customer,
           1 + floor(200 * random() ^ 1.5)::int     AS product_id,
           CASE WHEN q < 0.60 THEN 1
                WHEN q < 0.85 THEN 2
                WHEN q < 0.95 THEN 3
                WHEN q < 0.98 THEN 4
                ELSE 5 END                          AS quantity,
           CASE WHEN r < 0.75 THEN 'paid'
                WHEN r < 0.80 THEN 'payment_failed'
                ELSE 'pending' END                  AS status
    FROM (SELECT n, random() AS q, random() AS r FROM generate_series(1, 8000000) AS n) AS draws
) AS s
JOIN products AS p ON p.id = s.product_id
ORDER BY s.n;

COMMIT;

-- Refresh the statistics the query planner uses to choose between an index and a full scan
ANALYZE products;
ANALYZE orders;
