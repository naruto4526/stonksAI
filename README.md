# stonksAI

News-driven trading research for Indian equities: read NSE/BSE corporate filings as they
are published, let an LLM judge each one, paper-trade the result and measure it.

- `decision-service/`: Python. Polls the NSE and BSE filings, groups them into events and
  decides each one live with an LLM. A live buy or sell becomes a row in the `signals` table.
  See [decision-service/README.md](decision-service/README.md).
- `trading-service/`: Java and Spring Boot. Reads the signals and snapshots the market for each
  from Kite Connect's live prices; later, measurement, paper trades and P&L. See
  [trading-service/README.md](trading-service/README.md).

The two share one PostgreSQL database and nothing else.

## Running everything

Docker Desktop must be running. From this folder (`D:\repos\stonksAI`):

```bash
cp .env.example .env              # once: then set POSTGRES_PASSWORD, ANTHROPIC_API_KEY and the Kite keys in .env
docker compose up -d --build      # postgres, then init, then poller, decider and trader
docker compose ps                 # poller, decider and trader "Up ... (healthy)"; init "Exited (0)"
docker compose logs -f trader     # the login, the live feed and the signals as they arrive
docker compose stop               # stop everything; the database stays
```

**Each trading day after 07:35:** log in to Kite at http://127.0.0.1:8080/kite/login (Zerodha's
own page; the login lasts until 07:30 the next morning). Without it, signals are still recorded,
without prices. http://127.0.0.1:8080/kite/status shows the login and the live feed.

`.env` (passwords and keys) sits here, beside `docker-compose.yml`, and is never committed. The
database volume, `decision-service_stonks-pgdata`, is marked external: compose never creates or
deletes it, so even `docker compose down -v` leaves the data alone. On a new computer, create it
once before the first `up`: `docker volume create decision-service_stonks-pgdata`.
