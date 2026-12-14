-- What the trading service did with each signal from the decision service (its signals table).
-- One row per signal: accepted (waiting for the paper broker, phase 3) or skipped, with the reason.
-- The decision id is the key, so a signal is never handled twice.
CREATE TABLE trading.signal_outcomes (
    decision_id       BIGINT PRIMARY KEY,
    event_id          BIGINT NOT NULL,
    nse_symbol        TEXT,
    action            TEXT NOT NULL,
    entry             TEXT,
    session_date      DATE NOT NULL,
    outcome           TEXT NOT NULL CHECK (outcome IN ('accepted', 'skipped')),
    reason            TEXT,
    signal_created_at TIMESTAMPTZ,
    recorded_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT signal_outcomes_reason CHECK ((outcome = 'skipped') = (reason IS NOT NULL))
);

CREATE INDEX signal_outcomes_session ON trading.signal_outcomes (session_date, outcome);
