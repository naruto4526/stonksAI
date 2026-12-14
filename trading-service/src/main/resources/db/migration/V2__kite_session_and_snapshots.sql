-- The day's Kite login. A login lasts until Zerodha's next morning flush (07:30); a new login, or
-- Kite rejecting the token, ends the previous one. The access token is stored as is: the
-- database is reachable from this PC only, and real orders would also need the registered static IP.
CREATE TABLE trading.kite_session (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id      TEXT,
    access_token TEXT NOT NULL,
    logged_in_at TIMESTAMPTZ NOT NULL,
    valid_until  TIMESTAMPTZ NOT NULL,
    ended_at     TIMESTAMPTZ,
    end_reason   TEXT
);

-- The market around each signal when it arrived: the stock's price, best bid and ask and the day's
-- volume, its price at news time and at decision time (from 1-minute bars in memory), and the
-- Nifty 50 at the same points. Without live prices, status says why. Phase 2 adds the later
-- points from candles.
CREATE TABLE trading.signal_snapshots (
    decision_id       BIGINT PRIMARY KEY,
    taken_at          TIMESTAMPTZ NOT NULL,
    status            TEXT NOT NULL,
    nse_symbol        TEXT,
    instrument_token  BIGINT,
    last_price        NUMERIC(14, 4),
    bid               NUMERIC(14, 4),
    ask               NUMERIC(14, 4),
    bid_quantity      BIGINT,
    ask_quantity      BIGINT,
    volume_today      BIGINT,
    quote_at          TIMESTAMPTZ,
    price_at_news     NUMERIC(14, 4),
    price_at_decision NUMERIC(14, 4),
    nifty_last        NUMERIC(14, 4),
    nifty_at_news     NUMERIC(14, 4),
    nifty_at_decision NUMERIC(14, 4),
    note              TEXT
);
