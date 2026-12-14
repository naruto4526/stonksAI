### Trading service: to do

- Decisions still open
    - **Capital and limits:** paper capital, maximum per trade, maximum open positions, trades per day, daily loss limit (FR-11, FR-17). Placeholder settings until decided. Some size is needed even for paper trades, because charges (brokerage, STT, fees) depend on it.
    - **Exit rules:** stop-loss %, target %, time stop, square-off time (FR-13). Square-off must come before Zerodha's own automatic intraday square-off. The paper broker waits for these; measurement doesn't.
    - **Confidence threshold for real money:** paper trading takes buys and sells from 35% confidence (the decider's `--min-confidence 35`, set 12 Dec 2026). Choose the real threshold from the phase 2 scores and the phase 3 paper P&L by confidence band.
    - **Latest entry time:** with intraday only, a signal late in the session leaves little time before square-off. Decide a cut-off (no new entries after a set time) along with the exit rules. The decision service already skips news seen after 15:00 on its session day; the trader's cut-off can be the same or earlier (placeholder: 14:30).

- Revisit later (decided for now on 12 Dec 2026)
    - **Shorts:** sell decisions are kept, recorded and skipped. Adding shorts later means intraday short sells, paper fills at the bid, stops above the entry, and the risk checks mirrored. Revisit once measurement shows how well the "down" calls do.
    - **After-hours signals, including filings before the 09:15 open:** skipped for now. Revisit once measurement shows how they move from the next open. Look at the early-morning filings first, since those can be traded at the open the same day.

- Needed from you
    - ~~Kite Connect subscription, app, key and secret in `.env`~~ (done 13 Dec 2026).
    - ~~Check the app's redirect URL~~ (the login worked on 14 Dec 2026, so it's right).
    - **Refresh `decision-service/data/securities/nse_equity_l.csv`** (it's from 19 Nov): three ISINs in the Nifty 500 list aren't in it, so neither service can follow them: INE041025011, INE0FDU25010, INE2OVN25015. Download NSE's current `EQUITY_L.csv` over it, then `docker compose run --rm init` and `docker compose restart poller trader`.
    - **Keep the PC awake on trading days, 09:00 to 15:35** (Windows: Settings > System > Power > "Make my device sleep after": Never, while plugged in). It slept from about 11:40 to 14:10 on 14 Dec 2026.
    - **Java 25 and Maven** on Windows, only if you want to build or run `PostgresIT` outside Docker.

- Phase 0: skeleton (no Kite subscription needed). **Done 12 Dec 2026.**
    - **First build and run on Windows: done 12 Dec 2026, 17:25.** The image built in 93 s with the unit tests passing; all four services healthy; the existing database carried over (volume warning as expected); Flyway created `trading` at V1; the intake took the lock and listens.
    - **Made-up signals check: passed 12 Dec 2026, 17:33.** Three test signals after the close came out `expired`, `long_only` and `after_hours`, each recorded within milliseconds of its NOTIFY (17:33:38.974–.979).
    - Done:
        - **One compose file at the repository root:** builds from `./decision-service` and `./trading-service`; the data folder stays in `decision-service\data`; the database volume is pinned to its old name, `decision-service_stonks-pgdata`; one `.env` at the root (the Python commands look in their folder, then one up); READMEs updated.
        - **The `signals` table in the decision service:** a row for each live buy or sell decision, in the same transaction, plus `NOTIFY stonks_signals` with the decision id (PostgreSQL). Not for replays or `none` decisions; no backfill. Deleting a decision deletes its signal. 161 Python tests pass on SQLite and PostgreSQL; the NOTIFY checked with a real listener.
        - **Maven project:** Java 25, Spring Boot 4.2.0, Flyway, the PostgreSQL driver, Actuator, JUnit, Testcontainers. Placeholder capital, limits and exits in `application.yml`.
        - **The `trading` schema:** Flyway migration V1, `trading.signal_outcomes`. Positions (unique company + session) and fills come with phase 3.
        - **Signal intake:** LISTEN/NOTIFY plus a check every 5 s; idempotent on `decision_id`; outcomes accepted, or skipped as `long_only`, `after_hours` or `expired`. Exits with code 3 if the database connection is lost.
        - **One instance only:** the database lock `trader`, keyed like the poller's.
        - **Price feed:** an interface and a fake implementation.
        - **The `trader` container:** a two-stage Dockerfile (Maven and Java 25 to build, a Java 25 runtime to run, non-root user); starts after `init`; health check on `/actuator/health`; port 8080 on this PC only.
        - **Tests:** 25 unit tests (rules, intake loop, health, lock keys, settings, price feed), run by the image build; `PostgresIT` against a real PostgreSQL with `mvn verify` and Docker. Compiled and the unit tests run here against stand-ins for the libraries; the SQL run against PostgreSQL. The first real compile is your build.

- Later in the trading service
    - **Its own database login:** read-only on the decision service's tables, full rights on `trading` only, instead of sharing the `stonks` login.
    - **Run `PostgresIT` regularly:** it needs Java 25, Maven and Docker on the machine (or a Maven container given the Docker socket); the image build runs only the unit tests.
    - **A token rejected mid-day:** the token is checked each morning when the instrument list is downloaded. If Zerodha invalidates it during the day (a login from another app with the same key, say), the feed keeps trying to reconnect every 30 s without telling the login it ended. Fix: after a few failed reconnects, check the token with a REST call and end the login if Kite rejects it.
    - **NSE's 2027 holidays:** add them to `decision-service/data/securities/nse_holidays.txt` before 1 January, then restart (`init` rewrites the holidays table; the trader reads it each morning).

- Phase 1: Kite. Written 13 Dec 2026.
    - **First build and login: done 14 Dec 2026, 11:07.** The image built with the unit tests passing against the real Spring and Kite client; Flyway took `trading` to V2; `init` wrote 497 universe stocks (3 ISINs without an NSE symbol, see above) and 16 holidays; the login was stored until 07:30 the next day; Kite's list had all 497 stocks and the Nifty 50; the feed connected with 498 instruments in quote mode, ticking. The one signal of the morning (PATANJALI, 11:06) came before the login, so its snapshot is `no_session`, as designed.
    - **Fixed 14 Dec 2026: the reconnection settings.** The client refused -1 retries ("for ever"), which also skipped the 30 s interval, leaving its defaults: after a few failed tries it would have stopped until the next day. Now 1,000 tries at most 30 s apart, each value set on its own, and a unit test checks the real client accepts them.
    - **Fixed 14 Dec 2026: a reconnect that went unnoticed.** After the PC woke at 14:10, the client reconnected by itself and prices flowed, but its last event was "disconnected", so the trader kept the feed marked down: `/kite/status` said "disconnected" with the last tick 0 s ago, and every snapshot would have been recorded without prices. Now prices arriving mark the feed live (and re-send the subscriptions, keeping full mode), and a feed with no prices for 2 minutes while the market is open (09:16 to 15:29) is replaced by a new connection. Errors on the status page now show their time. Three unit tests, one replaying the 14:10 sequence.
    - **Still to check:** after rebuilding the trader, no "Reconnection settings refused" line and no last error on `/kite/status`; then a signal during market hours with a login, giving a snapshot line with a bid and ask. Then mark phase 1 done.
    - Done:
        - **Reference tables in the decision service:** `init` rewrites `universe` (ISIN, NSE symbol, series, company; from the Nifty 500 list and the security lists) and `holidays` (the built-in list plus `nse_holidays.txt`). A missing list leaves the table as it was. 170 Python tests pass on SQLite and PostgreSQL.
        - **The login:** `/kite/login` redirects to Zerodha; `/kite/callback` exchanges the request token at once; the login is stored in `trading.kite_session` (Flyway V2) until the next 07:30 flush; a login before 07:35 is flagged; a new login replaces the old one; a rejected token ends it.
        - **Instruments and the feed:** each trading day from 09:00 to 15:35 with a login: the NSE instrument list, the universe and the Nifty 50 in quote mode, full mode for stocks with a signal, subscriptions sent again after each reconnect; reminders every 15 minutes from 08:45 without a login; universe and holidays read once a day.
        - **Bars in memory:** latest price, volume, bid and ask; 120 minutes of 1-minute bars per instrument; the price at a moment is the close of the last whole minute before it (none if more than 15 minutes stale).
        - **Snapshots:** `trading.signal_snapshots` for every signal: price, bid and ask (waiting up to 5 s for full mode), volume, price at news and decision time, the Nifty at the same points; otherwise the reason there are none.
        - **Pages and health:** `/kite/status`; `kite` in `/actuator/health` (always UP, with the feed's state).
        - **Tests:** 85 unit tests (81 on 13 Dec; on 14 Dec the reconnection settings, a reconnect seen only through prices, and the silent-feed replacement), run here against stand-ins for Spring and Zerodha's client and by the image build for real, plus the settings binding; `PostgresIT` covers the new tables with `mvn verify`; the SQL was run against PostgreSQL with tables written by the real Python `init`.
    - The bars aren't stored: phase 2 fetches the candles after the close for every decision, which covers the window around each signal.

- Phase 2: measurement
    - After each close, fetch 1-minute candles (3 requests a second at most) for every live decision, traded or not, sells and after-hours signals included.
    - Record the price at news time, detection, decision, +5 min, +15 min, +1 h and the close, plus the Nifty at the same points (FR-21); for after-hours filings, the previous close and the next open.
    - Daily closes T−5 to T+5 for the stock and the Nifty (FR-22).
    - Direction scores by event type and by confidence band (35–49, 50–69, 70+), relative to the Nifty (FR-31). Every decision has a direction and confidence, so calls below the threshold are scored too.

- Phase 3: paper broker (after the capital, limit and exit decisions)
    - Tables: positions, with at most one per company per session (a unique key), and fills.
    - Entries at decision time and at news time + 15 minutes (FR-14); buys at the ask plus slippage; no fill at the price band or in a minute without trades; at most 5% of the minute's volume.
    - Exits: stop, target, time stop, square-off (FR-13).
    - Charges: brokerage, STT, exchange fees, SEBI fee, GST, stamp duty, from a rate table checked against Zerodha's current intraday rates (FR-20).
    - Risk checks (FR-11), the latest entry time, the daily loss limit and the kill switch (FR-17).
    - P&L per trade and per day, after charges.

- Phase 4: alerts and reports
    - Alerts by Telegram or email: trades, errors, kill switch, missing login (FR-24).
    - Report by event type and by confidence band: hit rate, average return, P&L after charges (FR-26).

- Before any real money (much later)
    - **Ask Zerodha whether automated orders are allowed** from a personal app under 10 orders a second. Developers on their forum quote a support article saying full automation is not permitted for retail traders; no answer found as of 12 Dec 2026.
    - **Go-live criteria:** how many weeks of paper trading, and what minimum hit rate and net return after charges.
    - **Static IP:** register it on the Kite developer console (one change per week).
    - **The real order path:** intraday (MIS) limit orders with a slippage cap, tracked to filled, partial or rejected (FR-12); market orders need market protection; the kill switch cancels open orders (FR-17).
