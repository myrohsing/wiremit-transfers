-- =============================================================================
-- Wiremit transfers service - reporting queries
-- =============================================================================
-- Each query starts with a "-- name:" marker so the test-suite can load and run
-- them individually. Run by hand with:  psql -f queries.sql
-- =============================================================================


-- name: a_pending_transfers_older_than_1_hour
-- (a) PENDING transfers older than 1 hour, with customer and recipient names.
--     Oldest first, so the most overdue transfer is at the top.
SELECT
    t.id                         AS transfer_id,
    c.full_name                  AS customer_name,
    r.full_name                  AS recipient_name,
    t.amount,
    t.fee,
    t.total,
    t.created_at,
    date_trunc('minute', now() - t.created_at) AS pending_for
FROM transfers  t
JOIN customers  c ON c.id = t.customer_id
JOIN recipients r ON r.id = t.recipient_id
WHERE t.status = 'PENDING'
  AND t.created_at < now() - interval '1 hour'
ORDER BY t.created_at ASC, t.id ASC;


-- name: b_monthly_totals_per_customer
-- (b) Total amount and total fees per customer for the current calendar month,
--     highest total amount first.
--     Cancelled and failed transfers are left out because that money was never
--     sent. To count PAID only, change the filter to: t.status = 'PAID'.
--     "This month" follows the database session time zone (UTC in the Docker setup).
SELECT
    c.id                  AS customer_id,
    c.full_name           AS customer_name,
    COUNT(*)              AS transfer_count,
    SUM(t.amount)         AS total_amount,
    SUM(t.fee)            AS total_fees
FROM transfers t
JOIN customers c ON c.id = t.customer_id
WHERE t.created_at >= date_trunc('month', now())
  AND t.created_at <  date_trunc('month', now()) + interval '1 month'
  AND t.status NOT IN ('CANCELLED', 'FAILED')
GROUP BY c.id, c.full_name
ORDER BY total_amount DESC, total_fees DESC, c.id ASC;


-- name: c_customers_with_no_transfers
-- (c) Customers who have never sent a transfer (any status counts as "sent").
--     NOT EXISTS is used instead of LEFT JOIN ... IS NULL: same result, clearer
--     intent, and it can stop at the first matching transfer.
SELECT
    c.id,
    c.full_name,
    c.email,
    c.created_at
FROM customers c
WHERE NOT EXISTS (
    SELECT 1
    FROM transfers t
    WHERE t.customer_id = c.id
)
ORDER BY c.id;
