-- =============================================================================
-- Wiremit transfers service - sample data
-- =============================================================================
-- Load AFTER schema.sql:  psql -v ON_ERROR_STOP=1 -f sample_data.sql
--
-- 5 customers, 7 recipients, 13 transfers covering all four statuses.
-- Dates are relative to now(), so the queries in queries.sql return meaningful
-- rows whenever this file is loaded:
--   * GREATEST(date_trunc('month', now()), now() - interval 'N days') means
--     "about N days ago, but never earlier than the 1st of this month".
--   * date_trunc('month', now()) - interval 'N days' is always LAST month.
-- Fee rule used below: 3% of amount, rounded half-up to cents, minimum 2.00.
-- =============================================================================

BEGIN;

INSERT INTO customers (id, full_name, email) VALUES
    (1, 'Tendai Moyo',      'tendai.moyo@example.com'),
    (2, 'Rudo Chikwanha',   'rudo.chikwanha@example.com'),
    (3, 'Tafadzwa Ndlovu',  'tafadzwa.ndlovu@example.com'),
    (4, 'Nyasha Sibanda',   'nyasha.sibanda@example.com'),   -- saved a recipient, never sent
    (5, 'Chiedza Mutasa',   'chiedza.mutasa@example.com');   -- brand new, nothing yet

INSERT INTO recipients (id, customer_id, full_name, phone, country_code) VALUES
    (1, 1, 'Farai Moyo',        '+263771000001', 'ZW'),
    (2, 1, 'Grace Phiri',       '+265991000002', 'MW'),
    (3, 2, 'Kudzai Chikwanha',  '+263772000003', 'ZW'),
    (4, 2, 'Thandiwe Dube',     '+27821000004',  'ZA'),
    (5, 3, 'Blessing Ncube',    '+263773000005', 'ZW'),
    (6, 3, 'Memory Banda',      '+265991000006', 'MW'),
    (7, 4, 'Simba Sibanda',     '+263774000007', 'ZW');

INSERT INTO transfers (id, customer_id, recipient_id, amount, fee, total, status, created_at) VALUES
    -- Tendai (customer 1)
    ( 1, 1, 1,  100.00,  3.00,  103.00, 'PAID',      GREATEST(date_trunc('month', now()), now() - interval '2 days')),
    ( 2, 1, 1,  250.00,  7.50,  257.50, 'PAID',      GREATEST(date_trunc('month', now()), now() - interval '5 days')),
    ( 3, 1, 2,   50.00,  2.00,   52.00, 'PENDING',   now() - interval '3 hours'),          -- stuck > 1h
    ( 4, 1, 1,  500.00, 15.00,  515.00, 'PAID',      date_trunc('month', now()) - interval '5 days'),   -- last month

    -- Rudo (customer 2)
    ( 5, 2, 3, 1000.00, 30.00, 1030.00, 'PAID',      GREATEST(date_trunc('month', now()), now() - interval '1 day')),
    ( 6, 2, 4,   66.67,  2.00,   68.67, 'CANCELLED', GREATEST(date_trunc('month', now()), now() - interval '4 days')),
    ( 7, 2, 3,   75.50,  2.27,   77.77, 'PENDING',   now() - interval '26 hours'),         -- stuck > 1h
    ( 8, 2, 3,   10.00,  2.00,   12.00, 'FAILED',    date_trunc('month', now()) - interval '10 days'),  -- last month

    -- Tafadzwa (customer 3)
    ( 9, 3, 5,  200.00,  6.00,  206.00, 'PAID',      GREATEST(date_trunc('month', now()), now() - interval '3 days')),
    (10, 3, 6,  150.00,  4.50,  154.50, 'PENDING',   now() - interval '20 minutes'),       -- recent, NOT stuck
    (11, 3, 5,  300.00,  9.00,  309.00, 'PAID',      GREATEST(date_trunc('month', now()), now() - interval '6 hours')),
    (12, 3, 6,   83.50,  2.51,   86.01, 'FAILED',    GREATEST(date_trunc('month', now()), now() - interval '2 days')),
    (13, 3, 5,   40.00,  2.00,   42.00, 'PENDING',   now() - interval '90 minutes');       -- stuck > 1h

-- Ids were set explicitly above, so move the identity sequences past them.
SELECT setval(pg_get_serial_sequence('customers',  'id'), (SELECT max(id) FROM customers));
SELECT setval(pg_get_serial_sequence('recipients', 'id'), (SELECT max(id) FROM recipients));
SELECT setval(pg_get_serial_sequence('transfers',  'id'), (SELECT max(id) FROM transfers));

COMMIT;
