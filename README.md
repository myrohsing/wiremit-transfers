# Wiremit Transfers Service

A first version of the transfers service: customers send USD to saved recipients,
Wiremit charges **3% (minimum USD 2.00)**, the customer pays amount + fee, and every
amount must be between **USD 10 and USD 1,000**.

Stack: Python 3.13 · FastAPI · PostgreSQL 16 (psycopg 3) · pytest · Docker Compose · GitHub Actions.

## Where I focused, and why

**Backend correctness and data integrity.** This service moves money, so the
costliest bugs are wrong fees, invalid transfers and double-processing, not missing
screens. I made the basics work for all four tasks, then spent most of the time on:

- **Rules enforced twice.** The API validates input and returns clear 400s, and the
  database independently enforces the same rules (status values, amount range,
  `total = amount + fee`, and a composite foreign key so a transfer can only use a
  recipient that belongs to the same customer). A bug in one layer cannot corrupt data.
- **Exact money handling.** `Decimal` / `NUMERIC(12,2)` end to end, never floats.
- **Race-safe cancellation.** Cancel is one atomic `UPDATE ... WHERE status = 'PENDING'`,
  so two simultaneous cancels cannot both succeed (there is a test for this).
- **Tests at three layers (176 tests)** against a real PostgreSQL: unit tests for the
  fee, database constraint tests, and API tests for every endpoint.

I also added a small web page on top of the API (next section) so the service can be
tried without curl. It is a demo front end, not where the engineering effort went.

## The web page

Open <http://localhost:8000/> once the service is running. Pick a customer and one of
their saved recipients, type an amount, and the page shows the fee and total as you
type, using the same rules as the server. **Send** creates a `PENDING` transfer through
`POST /transfers`; the list on the right shows that customer's transfers, filters by
status (20 at a time, with **Show more**), and lets you cancel a pending one or mark it
paid or failed (this stands in for a payment provider's callback). Two drawers under the
form add a new customer or a new recipient for the selected customer. Every send carries
an `Idempotency-Key`, so a retry after a dropped connection cannot create a second transfer.

The design is modelled on banknotes. The line pattern behind the amount is guilloche, the
engraved work printed on currency, drawn in code (`app/static/guilloche.js`). It gets denser
as the amount rises and turns once when a transfer is created. Each transfer in the list
has its own small seal, generated from its id and amount and coloured by status.

The browser only previews the fee. The server recalculates fee and total itself and
ignores anything the page sends other than the three fields in the brief.

It is plain HTML, CSS and JavaScript served by the API, with no build step and no
external requests. The two fonts (Bodoni Moda and Hanken Grotesk, SIL Open Font
License) are bundled in `app/static/fonts/` with their licences.

The page uses two extra read-only endpoints, `GET /customers` and
`GET /customers/{id}/recipients`, so that it can fill its pickers.

## Run it

You need Docker with Compose.

```bash
cp .env.example .env          # then edit .env and set your own POSTGRES_PASSWORD
docker compose up --build     # starts Postgres + the API; loads schema.sql and sample_data.sql
```

The API is then at <http://localhost:8000> (interactive docs at `/docs`).

```bash
curl http://localhost:8000/health
curl http://localhost:8000/customers/1/transfers
curl -X POST http://localhost:8000/transfers -H 'content-type: application/json' \
     -d '{"customerId": 1, "recipientId": 1, "amount": 100}'
```

Reset the database to the sample data: `docker compose down -v && docker compose up --build`.
Run the report queries (use your `POSTGRES_USER` / `POSTGRES_DB` if you changed them):

```bash
# macOS / Linux / Git Bash
docker compose exec -T db psql -U wiremit -d wiremit < queries.sql
```

```powershell
# Windows PowerShell (the < redirect does not work there)
Get-Content queries.sql | docker compose exec -T db psql -U wiremit -d wiremit
```

The same calls from PowerShell:

```powershell
Invoke-RestMethod http://localhost:8000/health
Invoke-RestMethod -Method Post http://localhost:8000/transfers -ContentType 'application/json' `
  -Body '{"customerId": 1, "recipientId": 1, "amount": 100}'
```

## Run the tests

The tests need a PostgreSQL database. They **wipe and recreate the tables**, so they
refuse to run on any database whose name does not end in `_test`. By default they use
`<POSTGRES_DB>_test` and create it if it does not exist.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env              # if you have not already; set the same password
docker compose up -d db           # a Postgres to test against (or use your own)
pytest
```

Settings come from `.env` (or real environment variables, which take priority). If
port 5432 is already used on your machine, set `POSTGRES_PORT=5433` in `.env`.
The fee unit tests (`tests/test_fees.py`, `tests/test_config.py`) need no database.

Check style and test coverage the same way CI does:

```bash
ruff check .
pytest --cov=app --cov-report=term-missing --cov-fail-under=90
```

CI (`.github/workflows/ci.yml`) runs the linter, then the tests with a coverage floor,
against a Postgres service container on every push and pull request. It then starts the
Compose stack and calls the live API.

## API

| Endpoint | Behaviour |
|---|---|
| `GET /health` | `200 {"status":"ok"}`; `503` if the database cannot be reached |
| `POST /transfers` | Body `customerId`, `recipientId`, `amount`. Validates, calculates fee and total, saves as `PENDING`, returns `201` with a `Location` header. `400` with a clear message for invalid input. Optional `Idempotency-Key` header: repeating a request with the same key returns the original transfer (`200`) instead of creating another; reusing the key for a different request is `409`. |
| `GET /transfers/{id}` | The transfer, or `404` |
| `PATCH /transfers/{id}/cancel` | Cancels a `PENDING` transfer (`200`). `409` if it is not `PENDING`, `404` if unknown |
| `PATCH /transfers/{id}/status` | Body `{"status": "PAID"}` or `"FAILED"`. Settles a `PENDING` transfer once (`200`). `409` if it is not `PENDING`, `404` if unknown, `400` for any other status |
| `GET /customers/{id}/transfers` | Newest first. Optional `?status=PENDING\|PAID\|FAILED\|CANCELLED` (case-insensitive). Paged with `?limit=` (1-200, default 50) and `?offset=`; the `X-Total-Count` header holds the full match count. `404` for an unknown customer, `400` for an invalid status or paging value |
| `GET /customers` | Extra, for the web page: all customers (id, fullName, email) |
| `GET /customers/{id}/recipients` | Extra, for the web page: that customer's saved recipients. `404` for an unknown customer |
| `POST /customers` | Body `{"fullName", "email"}`. Creates a customer (`201`). `409` if the email is taken (case-insensitive), `400` for invalid input |
| `POST /customers/{id}/recipients` | Body `{"fullName", "countryCode", "phone"?}`. Saves a recipient (`201`). `404` for an unknown customer, `400` for invalid input |

A transfer looks like this (`amount`, `fee` and `total` are JSON numbers in USD):

```json
{"id": 14, "customerId": 1, "recipientId": 1, "amount": 100.0, "fee": 3.0,
 "total": 103.0, "status": "PENDING", "createdAt": "2026-12-07T22:39:57.790340+02:00"}
```

Every error has the same shape: `{"error": "<code>", "message": "<plain English>"}`;
validation errors also list every problem in `details`, e.g.
`{"error":"invalid_request","message":"amount must be between 10.00 and 1000.00", ...}`.

## Decisions and assumptions

- **Fee rounding:** 3% rounded **half-up** to the cent, minimum 2.00. (Python's built-in
  `round` is banker's rounding, which would turn 2.505 into 2.50.)
- **Amounts** may have at most 2 decimal places. `10.001` is rejected rather than
  silently rounded, because that changes what the customer agreed to send. Amounts may
  be sent as a JSON number or a numeric string.
- **Unknown customer / recipient on `POST /transfers` is a `400`** (the brief asks for 400
  on invalid input). A recipient that does not exist and one owned by another customer
  get the same message, so one customer cannot probe for another's recipient ids.
- **Query (b)** counts `PENDING` and `PAID` transfers this month and leaves out
  `CANCELLED` and `FAILED`, since that money was never sent. A comment in `queries.sql`
  shows the one-word change to count `PAID` only. "This month" follows the database
  time zone (UTC in Docker).
- **Query (c):** a customer whose only transfers are cancelled still counts as having sent a transfer.
- **Money in JSON** is a number, not a string. Two-decimal values up to 1,030.00 round-trip
  exactly, and all arithmetic is done in `Decimal` and `NUMERIC`.
- **No cascading deletes:** financial history is never removed by deleting a customer or recipient.
- The amount limits are also a `CHECK` in the schema. That is deliberate for a first version
  (defence in depth) but means a limit change needs a schema migration as well as a code change.

## What was wrong with the original fee function

1. `amount * 0.3` charged **30%**, not 3%.
2. `fee == 2` is a comparison, not an assignment, so the **minimum fee was never applied**.
3. `round(fee)` rounded to **whole dollars** (fees are in cents), using banker's rounding.
4. Binary **floats** for money; fixed with `Decimal`.
5. **No validation**: negative, zero, `NaN`, `None` and `True` were accepted.

`tests/test_fees.py` covers the five cases in the brief, rounding edge cases, each
numeric input type, and every invalid input. I also checked the tests by temporarily
re-introducing three of these bugs; each made tests fail.

## Project layout

```
schema.sql         tables, constraints, indexes (Task 1)
sample_data.sql    5 customers, 7 recipients, 13 transfers, all four statuses
queries.sql        the three reporting queries (a), (b), (c)
app/fees.py        fee and amount rules (Task 2)
app/main.py        endpoints and error handling (Task 3)
app/db.py          connection pool and all SQL
app/schemas.py     request / response models
app/config.py      reads POSTGRES_* environment variables
app/static/        the web page: index.html, styles.css, app.js, guilloche.js, fonts/
tests/             fee, config, SQL/constraint and API tests
Dockerfile, docker-compose.yml, .env.example, .github/workflows/ci.yml   (Task 4)
```

## Not finished / what I would do next

Not built:
- **No mobile app.** The web page works at phone width, but there is no Flutter or native app.
- **USD only.** The service has no other currencies and no conversion. The fee rule, the USD 10 to
  1,000 limits and every amount column assume US dollars.
- **No login or accounts.** Any caller can read any customer's data, and the web page lists every
  customer. Real use needs authentication and an ownership check on every endpoint.
- **Mark paid / Mark failed are manual stand-ins.** Anyone who can reach
  `PATCH /transfers/{id}/status` can settle a transfer. A real system would accept that only from an
  authenticated payment provider, and keep a history of every status change.
- **The web page has no automated tests.** I checked it by hand in a real browser (quote maths
  against the server's fee rules, validation messages, create, cancel, settle, add customer and
  recipient, filters, Show more, phone width). The files it depends on are covered by API tests,
  but a browser test (for example Playwright) would be the next addition.
- **Country codes are only checked for shape** (two capital letters), not against the list of
  real ISO country codes.
- **No schema migrations.** `schema.sql` is loaded once on first start. Adding the idempotency
  column meant an existing database had to be recreated (`docker compose down -v`) or altered by hand.
- **Offset paging can shift** if new transfers arrive while someone is paging through a list, and
  idempotency keys are kept forever.

Next, in rough priority order:
1. **Authentication**, so a caller can only act on their own customer's data.
2. **Payment-provider integration:** accept status changes only from a verified provider callback
   (signed webhook), instead of the open `PATCH /transfers/{id}/status`.
3. **A status-history / audit table** recording every change to a transfer, with who or what made it.
4. **Schema migrations** (e.g. Alembic) instead of loading `schema.sql` once on first start.
5. **Keyset paging** ("after this id") instead of offset paging, and **expiry of old idempotency keys**.
6. **Validate country codes** against ISO 3166.
7. **Browser tests** (Playwright) for the web page.
8. **Structured logging, request ids and metrics; rate limiting.**
9. **Move the fee rate and amount limits into configuration.**
10. **Multiple currencies and conversion.** Let a customer send in one currency and the recipient
    receive another. This needs:
    - a `currencies` table with each currency's decimal places (ISO 4217; for example JPY has none),
      so rounding stays exact;
    - exchange rates from a provider, stored with a timestamp, and a short-lived locked quote so the
      rate a customer sees is the rate they get;
    - the rate, the converted amount and the rate's timestamp saved on every transfer, so a past
      transfer can always be explained;
    - fee and amount limits defined per currency (or converted from USD), instead of the fixed
      USD 2.00 minimum and USD 10 to 1,000 range;
    - `Decimal` / `NUMERIC` end to end for the conversion, never floats, and a clear rule for who
      bears the rounding and the margin.
