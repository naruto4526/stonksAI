# Trading service

The Java half of stonksAI. It takes the buy signals the decision service records, paper-trades
them against live prices from Zerodha's Kite Connect, and measures how good the decisions were.

**Status:** phase 0 (the skeleton) done on 12 Dec 2026. Phase 1 (Kite: the daily login, live
prices, a market snapshot for each signal) written on 13 Dec 2026; first built and logged in on
14 Dec, with all 497 universe stocks and the Nifty 50 in the live feed. Still to see: a snapshot
with a bid and ask. It doesn't trade yet. Open points are in [todo.md](todo.md).

## Scope for now

- **Paper trading only.** No real orders: fills are simulated from live prices.
- **Intraday only.** Every position is opened and closed in the same session; nothing is held
  overnight.
- **Long only.** Only buy signals are traded. The decision service still produces sell
  decisions: the trading service records each one as skipped and still scores whether its
  direction was right. Shorts may be added here later without changing the Python side.
- **After-hours signals are skipped.** A signal whose trade would start at the next open is not
  traded for now, whether the filing came after the close or before the 09:15 open. It is still
  measured from the next open, so this can be revisited with data.
- **Capital, limits and exit rules come later.** Until they are decided, they are settings
  with placeholder values.

## How it fits

```
decision-service                              trading-service
  poller -> events -> decider                   signal intake -> snapshot -> (paper broker, phase 3)
                         |                          ^              ^
                         v                          |              |
   PostgreSQL: decisions, signals, ----------------+     live feed (memory): Nifty 500 + Nifty
               universe, holidays (read only)                   ^
                                                                |
                                          Kite Connect: daily login, instruments, WebSocket ticks
```

The two services share the PostgreSQL database and nothing else. The decision service owns
its tables; the trading service only reads them, and keeps its own tables in a separate
schema, `trading`. All the containers run from one `docker-compose.yml` at the repository root.

## Parts

1. **Session** (phase 1). A login page, `http://127.0.0.1:8080/kite/login`, sends you to
   Zerodha's own login each trading morning (your password and 2FA go to Zerodha, never here).
   Zerodha redirects back to `/kite/callback` with a one-time request token, which the trader
   exchanges at once for the day's access token (FR-16). The token is kept in
   `trading.kite_session`, so a restart during the day needs no new login. Zerodha flushes every
   token at 07:30 and issues new ones from 07:35: log in after 07:35, and the login lasts until
   07:30 the next morning. A new login replaces the old one; if Kite rejects the token, the login
   is ended and the reminders start again.
2. **Instruments** (phase 1). Kite's NSE instrument list, downloaded each trading day before the
   feed starts, gives each stock its instrument number. Kite's list has no ISINs, so stocks are
   matched by NSE symbol; Kite appends the series to the symbol unless it is EQ
   (`ZUARIGLOB-BE`). The universe (the decider's Nifty 500, with symbols and series) and the
   holidays come from two tables the decision service's `init` writes.
3. **Market data** (phase 1). One WebSocket connection, on trading days from 09:00 to 15:35
   once logged in: the universe's stocks and the Nifty 50 in quote mode (price and volume). A
   stock with a signal goes into full mode (best bid and ask) for the rest of the day. Held in
   memory only: each instrument's latest price, volume and bid/ask, and its last 120 minutes as
   1-minute bars. After a dropped connection the client reconnects (up to 1,000 tries, at most
   30 seconds apart) and the subscriptions are sent again. Prices arriving count as connected,
   since the client doesn't always report its own reconnects; if none arrive for 2 minutes while
   the market is open (09:16 to 15:29), the trader opens a new connection.
4. **Signal intake** (phase 0). Reads new rows from the decision service's `signals` table,
   woken at once by PostgreSQL's LISTEN/NOTIFY, with a periodic check as a backstop. Sell
   signals, after-hours signals and signals from an earlier session are recorded as skipped
   straight away.
5. **Snapshots** (phase 1). For every signal, whatever its outcome: the stock's price, best bid
   and ask (waiting up to 5 seconds for full mode) and the day's volume on arrival, its price at
   news time and at decision time (the close of the last whole minute before each, from the bars
   in memory), and the Nifty at the same points (FR-21's first points). Without live prices the
   snapshot records why (no login, after hours, a holiday, ...).
6. **Measurement** (phase 2). After each close, fetches 1-minute candles for every live decision
   (not only buys) and records the later price points of FR-21 and FR-22 against the Nifty, then
   scores them (FR-31). It works from candles, so it can be re-run, and covers events filed after
   hours or while the service was down.
7. **Paper broker** (phase 3). Two simulated entries per traded signal (at decision time, and at
   news time + 15 minutes); buys at the ask plus slippage; no fill while a stock is locked at its
   price band; at most 5% of a minute's volume; exits by stop, target, time stop and square-off
   before the close; all charges deducted (FR-13, FR-14, FR-20).
8. **Risk** (phase 3). Capital per trade, open positions, trades per day, liquidity, room before
   the price band, how far the price has already moved, the daily loss limit and a kill switch
   (FR-11, FR-17). At most one position per company per session, enforced by a unique key in the
   positions table, so several signals for one story can never open several trades.
9. **Real orders (later).** The same code path with the paper broker replaced by Kite's order
   API (FR-12). Not before the paper results pass the go-live criteria, a static IP is
   registered, and Zerodha has confirmed automated orders are allowed (see todo).

## The signals contract

The decision service's store writes one row in `signals` for each live decision whose action
is buy or sell, in the same transaction as the decision. In that transaction it also sends
`NOTIFY stonks_signals` with the decision id, which PostgreSQL delivers once it commits. The
trading service never writes to `signals`.

| Column | Meaning |
|---|---|
| `id` | Row number; the order signals are read in |
| `decision_id` | Unique; the key that makes intake idempotent (FR-18) |
| `event_id` | The event decided |
| `isin`, `nse_symbol` | The stock |
| `action` | `buy` or `sell`. Sells are skipped for now, but kept for scoring and for shorts later |
| `entry` | `today` (tradable now) or `next_open` (filed after the close or before the open; skipped for now) |
| `session_date` | The session the trade belongs to (`YYYY-MM-DD`) |
| `confidence`, `move_size`, `horizon` | From the model's answer |
| `news_time`, `decided_at` | When it was filed, and when it was decided |
| `created_at` | When the row was written |

Timestamps are ISO-8601 text in UTC, like every table of the decision service. The decision
service's `init` also rewrites two reference tables the trader reads: `universe` (ISIN, NSE
symbol, series, company) and `holidays` (date, name).

The trading service's own tables, in the schema `trading`:

| Table | What |
|---|---|
| `signal_outcomes` | One row per signal: `outcome` (`accepted` or `skipped`) and `reason` (`long_only`, `after_hours`, `expired`; later also risk limits), the signal's `created_at` and `recorded_at` (the difference is how long it took to arrive). An accepted signal waits for the paper broker (phase 3) |
| `signal_snapshots` | One row per signal: `status` (`ok`, `no_depth`, `no_price`, `unknown_symbol`, or why the feed wasn't live: `no_session`, `not_trading_day`, `before_hours`, `after_hours`, ...), `last_price`, `bid`, `ask` and their quantities, `volume_today`, `price_at_news`, `price_at_decision`, `nifty_last`, `nifty_at_news`, `nifty_at_decision` |
| `kite_session` | Each login: client id, access token, when, valid until, and when and why it ended |

## Running it

It runs as the `trader` container, from the one compose file at the repository root. From
`D:\repos\stonksAI`:

```bash
docker compose build trader       # Maven and Java 25 inside Docker; the unit tests run as part of it
docker compose up -d              # everything; trader starts after postgres and init
docker compose ps                 # trader "Up ... (healthy)" after about a minute
docker compose logs -f trader     # the login, the feed and the signals as they arrive
```

Then, in a browser on this PC:

- `http://127.0.0.1:8080/kite/login`: the **daily login**, each trading day after 07:35.
- `http://127.0.0.1:8080/kite/status`: the login, the live feed, the stocks in full mode.
- `http://127.0.0.1:8080/actuator/health`: `intake`, `db` and `kite` (the last is always UP;
  it shows the feed's state and the login).

The first build downloads Maven's libraries and takes a few minutes; later builds reuse them.

Keep the PC awake from 09:00 to 15:35 on trading days. While it sleeps, Docker sleeps too: no
filings are polled, no decisions are made and no prices arrive. On waking, the poller catches
up, but filings older than 30 minutes are skipped as stale, so that stretch of news is lost for
trading. (14 Dec 2026: asleep from about 11:40 to 14:10.)

**Set up once:** the Kite Connect app (developers.kite.trade) needs its redirect URL set to
`http://127.0.0.1:8080/kite/callback`, and its key and secret go into `.env` at the repository
root as `KITE_API_KEY` and `KITE_API_SECRET`. Without them the trader still records signals,
with snapshots marked `not_configured`.

At start it creates or upgrades its own schema, `trading` (Flyway; the decision service's
tables are never touched), takes the database lock `trader` so only one instance can run, and
listens on `stonks_signals`. A trading day then looks like this in the log:

```
Kite: log in each trading day after 07:35 at http://127.0.0.1:8080/kite/login
Reference data: 500 stocks in the universe, 16 holidays
No Kite login today: log in at http://127.0.0.1:8080/kite/login (after 07:35). Until then, signals are recorded without prices.
Kite login: AB1234 until 2026-12-15T07:30+05:30[Asia/Kolkata]
Instruments for 2026-12-14: 2,500 NSE stocks; 498 of 500 universe stocks found, not found: ...; NIFTY 50 found
Live prices: connected; 499 instruments in quote mode, 0 in full mode
signal #9412  event #8852  BUY AXISBANK  entry today, session 14 Dec  -> accepted, waiting for the paper broker
snapshot #9412  AXISBANK  -> ok: last 1180.5, bid 1180.45, ask 1180.55; at news 1172.1, at decision 1178.0; Nifty 24110.2
Live prices stopped: outside market hours
```

- **The login reminder** appears every 15 minutes from 08:45 until the close on a trading day
  without a login. Signals keep being recorded; their snapshots say `no_session`.
- **Wake-up:** a NOTIFY brings a signal in within a second or so; a check every 5 seconds
  catches anything a NOTIFY missed (the trader was restarting, say).
- **Restarts:** signals that arrived while it was down are read at start. Those whose session
  has since closed are recorded as `expired`, never traded late. The day's login survives a
  restart.
- **A lost database connection:** the service exits with code 3 and Docker starts it again,
  like the decision service.
- **Health:** `/actuator/health` is up while the database answers and the intake has finished
  a read in the last minute. The port is published on this PC only; `TRADER_PORT` in `.env`
  changes it from 8080 (and then the Kite app's redirect URL must change too).
- **Settings:** `src/main/resources/application.yml` (the feed's hours, the bars kept, the
  snapshot wait, the token flush time). Any of them can be overridden from the environment in
  `docker-compose.yml`, e.g. `TRADING_INTAKE_POLLINTERVAL: 10s`.

**Checking it with made-up signals.** Three signals with negative ids, which can't clash with
real ones. From the repository root in Git Bash, the whole block at once (or paste the SQL at
the prompt of `docker compose exec postgres psql -U stonks -d stonks`):

```bash
docker compose exec -T postgres psql -U stonks -d stonks <<'SQL'
INSERT INTO signals (decision_id, event_id, nse_symbol, action, entry, session_date, decided_at, created_at)
SELECT d, d, 'TEST', a, e, to_char(now() AT TIME ZONE 'Asia/Kolkata', 'YYYY-MM-DD'), now()::text,
       to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"+00:00"')
FROM (VALUES (-1, 'buy', 'today'), (-2, 'sell', 'today'), (-3, 'buy', 'next_open')) AS t (d, a, e);
NOTIFY stonks_signals, '-1';
SELECT pg_sleep(1);  -- give the trader a moment
SELECT decision_id, action, entry, outcome, reason, recorded_at - signal_created_at AS delay
FROM trading.signal_outcomes WHERE decision_id < 0 ORDER BY decision_id DESC;
SELECT decision_id, status, last_price, bid, ask FROM trading.signal_snapshots WHERE decision_id < 0;
DELETE FROM trading.signal_outcomes WHERE decision_id < 0;   -- clean up
DELETE FROM trading.signal_snapshots WHERE decision_id < 0;
DELETE FROM signals WHERE decision_id < 0;
SQL
```

Expected: -1 `accepted` (or `expired` after 15:30), -2 `skipped` `long_only`, -3 `skipped`
`after_hours`, each with a delay well under a second, and three lines in the trader's log. The
snapshots say why there are no prices (`TEST` isn't a real stock: `unknown_symbol` while the
feed is live, otherwise the feed's state).

**Tests.** `mvn package` runs the unit tests (the rules, the intake loop, the login, the
instruments, the bars, the feed's start and stop, the snapshots, the pages, all with fakes
instead of Kite and the database); the image build runs them too. `mvn verify` also runs
`PostgresIT` against a real PostgreSQL in a throwaway container, which needs Java 25, Maven and
Docker on the machine; without Docker it is skipped.

## Layout

```
pom.xml                        Maven: Java 25, Spring Boot 4.2, Flyway, PostgreSQL, Actuator, Kite Connect 4.0.1
Dockerfile                     build with Maven, run on a Java 25 runtime as a non-root user
src/main/java/com/stonksai/trading/
  TradingApplication.java      the entry point
  config/                      settings (application.yml) and the wiring
  signals/                     the signal, the rules, the store, the intake loop, snapshots, health
  db/                          the control connection: the lock and LISTEN/NOTIFY
  kite/                        Kite Connect: the REST calls and the WebSocket feed (the only code using Zerodha's client)
  session/                     the day's login, kept in trading.kite_session
  market/                      market hours, reference data, instruments, the bars in memory, the feed manager
  web/                         the login, callback and status pages
src/main/resources/
  application.yml              settings, including the Kite times and the paper-trading placeholders
  db/migration/                Flyway migrations for the trading schema (V1: signal_outcomes;
                               V2: kite_session, signal_snapshots)
src/test/java/                 unit tests (*Test), fakes, and the database test (PostgresIT)
```

## Kite Connect: what applies (checked 12–14 Dec 2026)

- **Plan:** the paid Connect plan, ₹500 a month per API key, for live WebSocket prices and
  historical candles. The free Personal plan has no market data.
- **Login:** a manual browser login once a day is an exchange requirement; Zerodha advises
  against automating it. Zerodha flushes access tokens at 07:30 each morning and issues new
  ones from 07:35. The request token from the redirect lasts a few minutes and works once.
- **Feed modes:** `ltp` (8 bytes a tick), `quote` (44 bytes: price, volume, OHLC), `full`
  (184 bytes: plus five levels of market depth). A tick is sent whenever any value in the mode
  changes, so `full` is far busier. After the close, ticks come with empty depth.
- **Limits:** one WebSocket connection carries up to 3,000 instruments (3 connections per API
  key); historical candles 3 requests a second; quotes 1 a second; orders 10 a second, 400 a
  minute, 5,000 a day.
- **Instruments:** the list is generated once a day before the market opens; it has no ISINs.
- **Reconnection (Java client):** the ticker reconnects by itself, but the maximum number of
  tries must be positive. -1 ("for ever", in older versions and still in the 4.0.1 Javadoc) is
  refused with "Maximum retries can't be less than 0" (seen 14 Dec 2026).
- **Static IP:** required for API orders since 1 April 2026, changeable once a week. Not needed
  while paper trading, as data calls aren't restricted.
- **Data:** Kite data must not be shown or redistributed outside your own use.

## Stack

- Java 25 (the current long-term-support release) and Spring Boot 4.2 (4.2.0, released 19 Nov
  2026), built with Maven.
- Zerodha's official Kite Connect Java client, 4.0.1 (login, instruments, the WebSocket feed).
- PostgreSQL: the same database as the decision service, in its own schema `trading`, with
  numbered Flyway migrations.
- JUnit and Testcontainers for tests.
- A `trader` container beside `poller` and `decider`, all in the one `docker-compose.yml` at the
  repository root, with Spring Boot Actuator health endpoints and a database lock so only one
  instance runs.

## Phases

0. **Skeleton** (done 12 Dec 2026): one compose file at the repository root, the `signals`
   table in the decision service, the Maven project, the `trading` schema, the container,
   health checks, signal intake with the long-only, after-hours and expiry skips.
1. **Kite** (written 13 Dec 2026): the daily login, instruments, live prices for the Nifty 500
   and the Nifty, a market snapshot for each signal.
2. **Measurement:** candles after each close, the later FR-21 and FR-22 price points, direction
   scores by event type and confidence band. Needs no capital or exit decisions.
3. **Paper broker:** entries, exits, charges, positions, risk checks, the kill switch, P&L.
   Needs the capital, limit and exit decisions.
4. **Alerts and reports** (FR-24, FR-26).
5. **Real orders**, much later (see todo).

## Decisions

| Date | Decision |
|---|---|
| 12 Dec 2026 | Signals reach the trading service through the database (a `signals` table plus LISTEN/NOTIFY), not HTTP |
| 12 Dec 2026 | Paper trading only for now |
| 12 Dec 2026 | Intraday only: every position is closed the same session |
| 12 Dec 2026 | Long only for now. The decision service keeps producing sell decisions; the trading service skips and scores them, and may add shorts later |
| 12 Dec 2026 | After-hours signals are skipped for now, both after the close and before the 09:15 open; they are still measured |
| 12 Dec 2026 | Live prices for the whole Nifty 500 and the Nifty are held in memory; only data tied to a signal is stored |
| 12 Dec 2026 | Capital, limits and exit rules to be decided later in development |
| 12 Dec 2026 | Java and Spring Boot, built with Maven |
| 12 Dec 2026 | One `docker-compose.yml` at the repository root for all services |
| 12 Dec 2026 | Paper trading takes signals from 35% confidence: the decider runs with `--min-confidence 35` (its default is 70). The threshold for real money is set later from the measured and paper results by confidence band |
| 13 Dec 2026 | The feed runs in quote mode; a stock goes into full mode (bid and ask) when a signal for it arrives |
| 13 Dec 2026 | The decision service's `init` writes the `universe` and `holidays` tables; the trader reads them |
| 13 Dec 2026 | The day's access token is kept in the database, so a restart needs no new login |
| 13 Dec 2026 | Without a login, signals are still recorded (snapshots say `no_session`); the log reminds every 15 minutes from 08:45, and the health check stays UP |
| 13 Dec 2026 | Zerodha's official Java client (4.0.1) for login, instruments and the feed |

These decisions are recorded here, not in the requirements doc. Where they differ from it (its
open questions on direction, after-hours signals and market data, and its section 3.2 choice of
HTTP or gRPC between Python and Java), this table is the current record.

## Sources

- Kite Connect plans: https://support.zerodha.com/category/trading-and-markets/general-kite/kite-api/articles/what-are-the-charges-for-kite-apis
- Static IP rule: https://support.zerodha.com/category/trading-and-markets/general-kite/kite-api/articles/static-ip
- Daily login: https://kite.trade/forum/discussion/16226/how-to-keep-the-api-running
- Login flow and token exchange: https://kite.trade/docs/connect/v3/user
- Token flush at 07:30, new tokens from 07:35: https://kite.trade/forum/discussion/comment/53236/
- WebSocket modes: https://kite.trade/docs/connect/v3/websocket/
- Instruments list: https://kite.trade/docs/connect/v3/market-data-and-instruments
- Order limits: https://kite.trade/forum/discussion/comment/52868/
- Official Java client: https://github.com/zerodha/javakiteconnect (API: https://kite.trade/docs/javakiteconnect/v3/)
- Requirements and design (FR numbers): the stonksAI requirements doc
